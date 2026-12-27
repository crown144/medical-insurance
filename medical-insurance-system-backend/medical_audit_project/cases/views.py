# cases/views.py
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from data_adapter.emr_db import AmbiguousEmrRecordError, HainanEmrError, HainanEmrUnavailableError
from data_adapter.medical_api import MedicalAPI
from data_adapter.source_db import get_source_db_config
from .hainan import get_hainan_history_case, get_hainan_task_case, is_hainan_cache_key
from .models import Case
from tasks.models import Task

class PatientCaseView(APIView):
    def get(self, request, *args, **kwargs):
        hospitalization_id = request.query_params.get('hospitalization_id')
        if not hospitalization_id:
            return Response({"error": "缺少 hospitalization_id 参数"}, status=status.HTTP_400_BAD_REQUEST)
        if is_hainan_cache_key(hospitalization_id):
            return Response({'error': '病历未找到。'}, status=status.HTTP_404_NOT_FOUND)

        task_id = request.query_params.get('task_id')
        mdc_org_cd = (request.query_params.get('mdc_org_cd') or '').strip()
        if task_id is not None:
            try:
                if not task_id.isdecimal() or not 0 < int(task_id) < 2**63:
                    raise ValueError
                task = Task.objects.only('mdc_org_cd', 'data_source', 'dss_nm', 'hospitalization_ids').get(pk=task_id)
            except (Task.DoesNotExist, ValueError):
                return Response({'error': '任务未找到。'}, status=status.HTTP_404_NOT_FOUND)
            if task.data_source == Task.DataSource.HAINAN_EMR:
                return self._hainan_case(task, hospitalization_id)
            mdc_org_cd = mdc_org_cd or (task.mdc_org_cd or '').strip()

        cache_keys = [f'{mdc_org_cd}:{hospitalization_id}'] if mdc_org_cd else [hospitalization_id]
        if is_hainan_cache_key(cache_keys[0]):
            return Response({'error': '病历未找到。'}, status=status.HTTP_404_NOT_FOUND)

        # 这里的逻辑和 Celery 里的 get_patient_data 保持一致：
        # 优先使用带机构代码的缓存，避免同住院号跨机构或旧缓存污染详情页。
        for cache_key in cache_keys:
            try:
                case = Case.objects.get(pk=cache_key)
                return Response(case.json_content)
            except Case.DoesNotExist:
                pass # 缓存未命中

        try:
            # 在生产模式下，我们假设 LOCAL_DEV_MODE=False
            medical_api = MedicalAPI(db_config=get_source_db_config())
            result = medical_api.get_patient_final_json_data(hospitalization_id, mdc_org_cd or None)

            if result.get('success'):
                patient_json = result['json_data']
                Case.objects.update_or_create(
                    hospitalization_id=cache_keys[0],
                    defaults={'json_content': patient_json}
                )
                return Response(patient_json)
            else:
                return Response({"error": f"获取数据失败: {result.get('error')}"}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def _hainan_case(self, task, hospitalization_id):
        if hospitalization_id not in task.hospitalization_ids:
            history = get_hainan_history_case(task, hospitalization_id)
            if history is None:
                return Response({'error': '该任务不包含此住院号。'}, status=status.HTTP_404_NOT_FOUND)
            return Response(history)
        try:
            record = get_hainan_task_case(task, hospitalization_id)
        except AmbiguousEmrRecordError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_409_CONFLICT)
        except HainanEmrUnavailableError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except HainanEmrError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
        if record is None:
            return Response({'error': '海南三医病历未找到。'}, status=status.HTTP_404_NOT_FOUND)
        return Response(record)
