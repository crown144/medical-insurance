# cases/views.py
import json
import os
import uuid
from pathlib import Path

from django.conf import settings
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from data_adapter.medical_api import MedicalAPI
from data_adapter.source_db import get_source_db_config

from .models import Case
from tasks.models import Task


def extract_patient_name(patient_json):
    if not isinstance(patient_json, dict):
        return ""

    candidate_keys = {"姓名", "患者姓名", "病人姓名", "名字", "患者名称"}

    def walk(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in candidate_keys and isinstance(item, str):
                    return item.strip()
                found = walk(item)
                if found:
                    return found
        elif isinstance(value, list):
            for item in value:
                found = walk(item)
                if found:
                    return found
        return ""

    return walk(patient_json)


class CaseListView(APIView):
    def get(self, request, *args, **kwargs):
        items = []

        if getattr(settings, 'DEMO_MODE', False):
            # The demo selector represents the files currently available to the
            # demo. Database rows are runtime caches and may outlive a removed
            # JSON file, so including them would expose stale selections.
            mock_dir = Path(settings.BASE_DIR) / 'mock_patient_data'
            if mock_dir.exists():
                for json_file in sorted(mock_dir.glob('*.json')):
                    hospitalization_id = json_file.stem
                    patient_name = ""
                    try:
                        patient_name = extract_patient_name(
                            json.loads(json_file.read_text(encoding='utf-8'))
                        )
                    except Exception:
                        patient_name = ""
                    items.append({
                        "hospitalization_id": hospitalization_id,
                        "patient_name": patient_name,
                    })
            for case in Case.objects.filter(hospitalization_id__startswith='UPLOAD-').order_by('-last_updated'):
                items.append({
                    'hospitalization_id': case.hospitalization_id,
                    'patient_name': extract_patient_name(case.json_content),
                })
            return Response(items)

        # Include available demo files even when the server is running in
        # non-demo mode, while preserving the existing database case list.
        mock_dir = Path(settings.BASE_DIR) / 'mock_patient_data'
        if mock_dir.exists():
            for json_file in sorted(mock_dir.glob('*.json')):
                try:
                    patient_name = extract_patient_name(json.loads(json_file.read_text(encoding='utf-8')))
                except (OSError, ValueError):
                    patient_name = ''
                items.append({'hospitalization_id': json_file.stem, 'patient_name': patient_name})
        existing_ids = {item['hospitalization_id'] for item in items}
        for case in Case.objects.all().order_by('hospitalization_id'):
            if case.hospitalization_id in existing_ids:
                continue
            items.append({
                "hospitalization_id": case.hospitalization_id,
                "patient_name": extract_patient_name(case.json_content),
            })

        return Response(items)

class CaseUploadView(APIView):
    def post(self, request):
        upload = request.FILES.get('file')
        if not upload or not upload.name.lower().endswith('.json'):
            return Response({'error': 'Select a JSON medical record.'}, status=status.HTTP_400_BAD_REQUEST)
        if upload.size > 10 * 1024 * 1024:
            return Response({'error': 'The file must be 10 MB or smaller.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            content = json.loads(upload.read().decode('utf-8-sig'))
        except (UnicodeDecodeError, ValueError):
            return Response({'error': 'The file must contain valid UTF-8 JSON.'}, status=status.HTTP_400_BAD_REQUEST)
        if not isinstance(content, dict) or not content:
            return Response({'error': 'The medical record must be a non-empty JSON object.'}, status=status.HTTP_400_BAD_REQUEST)
        case_id = f'UPLOAD-{uuid.uuid4().hex}'
        Case.objects.create(hospitalization_id=case_id, json_content=content)
        return Response({'hospitalization_id': case_id, 'patient_name': extract_patient_name(content)}, status=status.HTTP_201_CREATED)


class PatientCaseView(APIView):
    def get(self, request, *args, **kwargs):
        hospitalization_id = request.query_params.get('hospitalization_id')
        if not hospitalization_id:
            return Response({"error": "缺少 hospitalization_id 参数"}, status=status.HTTP_400_BAD_REQUEST)

        task_id = request.query_params.get('task_id')
        mdc_org_cd = (request.query_params.get('mdc_org_cd') or '').strip()
        if task_id and not mdc_org_cd:
            try:
                task = Task.objects.only('mdc_org_cd').get(pk=task_id)
                mdc_org_cd = (task.mdc_org_cd or '').strip()
            except (Task.DoesNotExist, ValueError):
                pass

        cache_keys = [f'{mdc_org_cd}:{hospitalization_id}'] if mdc_org_cd else [hospitalization_id]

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
            if getattr(settings, 'DEMO_MODE', False):
                demo_path = os.path.join(settings.BASE_DIR, 'mock_patient_data', f'{hospitalization_id}.json')
                if os.path.exists(demo_path):
                    with open(demo_path, 'r', encoding='utf-8') as f:
                        patient_json = json.load(f)
                    Case.objects.update_or_create(
                        hospitalization_id=hospitalization_id,
                        defaults={'json_content': patient_json}
                    )
                    return Response(patient_json)
                return Response({"error": "Demo环境未找到病例数据"}, status=status.HTTP_404_NOT_FOUND)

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

# Create your views here.
