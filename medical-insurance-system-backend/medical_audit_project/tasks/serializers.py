from rest_framework import serializers
from django.conf import settings
from data_adapter.emr_db import HainanEmrUnavailableError, get_hainan_emr_url
from engine.split_admission import show_hainan_rule
from .models import Task
from rules.serializers import RuleSerializer
from rules.models import Rule

class TaskSerializer(serializers.ModelSerializer):
    rules = RuleSerializer(many=True, read_only=True)

    rule_ids = serializers.ListField(
        # 【修改1】改为非必须，以支持只选“超标准收费”等方案
        child=serializers.IntegerField(), write_only=True, required=False
    )

    # 这里的 source='selected_schemas' 非常关键
    # 它告诉 DRF：前端会传来一个叫 'selectedSchemas' 的字段，
    # 但在 validated_data 里，请把它变成 'selected_schemas' (小写)
    selectedSchemas = serializers.ListField(
        child=serializers.CharField(), source='selected_schemas', required=False
    )

    # 新增：重复收费子规则医保编码列表
    repeatChargingChildCodes = serializers.ListField(
        child=serializers.CharField(), source='repeat_charging_child_codes', write_only=True, required=False
    )

    # 新增：重复收费父-子医保编码对列表（格式："父/子"）
    repeatChargingPairs = serializers.ListField(
        child=serializers.CharField(), source='repeat_charging_pairs', write_only=True, required=False
    )

    class Meta:
        model = Task
        fields = ['id', 'name', 'status', 'hospitalization_ids', 'mdc_org_cd', 'data_source', 'dss_nm',
                  'summary', 'self_reflection',
                  'created_at', 'started_at', 'completed_at', 'rules',
                  'rule_ids', 'selectedSchemas', 'repeatChargingChildCodes', 'repeatChargingPairs']
        read_only_fields = ['status', 'summary', 'self_reflection', 'created_at', 'started_at', 'completed_at', 'rules']

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if data.get('rules'):
            overrides = {link.rule_id: link.feedback_code for link in instance.taskrule_set.all()
                         if link.feedback_code}
            for rule in data['rules']:
                if rule['id'] in overrides:
                    rule['rule_code'] = overrides[rule['id']]
                    rule['code_source'] = 'task_feedback'
                if instance.data_source == Task.DataSource.HAINAN_EMR:
                    show_hainan_rule(rule)
        # Older tasks append the first failure to the stored summary.
        summary, marker, _ = (data.get('summary') or '').partition('次规则审核。规则 ')
        if marker:
            data['summary'] = summary + '次规则审核。'
        return data

    def get_fields(self):
        fields = super().get_fields()
        # The task list only needs the summary. Case issues are fetched separately.
        action = getattr(self.context.get('view'), 'action', None)
        request = self.context.get('request')
        if (action in ('list', 'retrieve') and request is not None
                and request.query_params.get('include_rules') == 'false'):
            fields.pop('rules')
        return fields

    def validate_rule_ids(self, values):
        if Rule._meta.get_field('is_deleted').concrete:
            if Rule.objects.filter(pk__in=values, is_deleted=True).exists():
                raise serializers.ValidationError('所选规则已删除，请刷新规则列表后重新选择。')
        return values

    def validate(self, attrs):
        source = attrs.get('data_source', getattr(self.instance, 'data_source', Task.DataSource.LEGACY))
        if '分解住院' in attrs.get('selected_schemas', getattr(self.instance, 'selected_schemas', [])):
            visits = attrs.get('hospitalization_ids', getattr(self.instance, 'hospitalization_ids', []))
            if not isinstance(visits, list) or any(
                not isinstance(visit, str) or not 1 <= len(visit.strip()) <= 100 for visit in visits
            ):
                raise serializers.ValidationError({'hospitalization_ids': '每个住院号应为 1 至 100 个字符。'})
            unique = list(dict.fromkeys(visit.strip() for visit in visits))
            if source != Task.DataSource.HAINAN_EMR and len(unique) < 2:
                raise serializers.ValidationError({'hospitalization_ids': '分解住院需要至少两个不同的住院号。'})
            attrs['hospitalization_ids'] = unique
            if self.instance is None and not Rule.objects.filter(
                pk__in=attrs.get('rule_ids', []), type='分解住院',
            ).exists():
                raise serializers.ValidationError({'rule_ids': '请选择分解住院规则。'})
        if source == Task.DataSource.HAINAN_EMR:
            effective_org = (
                attrs.get('mdc_org_cd', getattr(self.instance, 'mdc_org_cd', ''))
                or getattr(settings, 'SOURCE_MDC_ORG_CD', '')
            ).strip()
            org_max_length = Task._meta.get_field('mdc_org_cd').max_length
            if not effective_org or len(effective_org) > org_max_length:
                raise serializers.ValidationError({'mdc_org_cd': f'请填写1至{org_max_length}个字符的医疗机构代码。'})
            visit_ids = attrs.get('hospitalization_ids', getattr(self.instance, 'hospitalization_ids', None))
            if not isinstance(visit_ids, list) or not visit_ids or any(
                not isinstance(visit, str) or not visit.strip() or len(visit.strip()) > 100
                for visit in visit_ids
            ):
                raise serializers.ValidationError({'hospitalization_ids': '请提供住院号列表，每个住院号为1至100个字符。'})
            attrs['mdc_org_cd'] = effective_org
            attrs['hospitalization_ids'] = list(dict.fromkeys(visit.strip() for visit in visit_ids))
            if self.instance is None or self.instance.data_source != source:
                try:
                    get_hainan_emr_url()
                except HainanEmrUnavailableError as exc:
                    raise serializers.ValidationError({'data_source': str(exc)}) from None
        elif attrs.get('dss_nm'):
            raise serializers.ValidationError({'dss_nm': '病种筛选适用于海南三医电子病历任务。'})
        elif self.instance and self.instance.data_source == Task.DataSource.HAINAN_EMR:
            attrs['dss_nm'] = ''

        if self.instance and self.instance.started_at and (
            Task.DataSource.HAINAN_EMR in (source, self.instance.data_source)
        ) and any(
            field in attrs and attrs[field] != getattr(self.instance, field)
            for field in ('data_source', 'mdc_org_cd', 'dss_nm', 'hospitalization_ids')
        ):
            raise serializers.ValidationError('已执行任务的病历来源和筛选条件不能修改，请创建新的任务。')
        return attrs

    def create(self, validated_data):
        # 1. 从验证数据中安全地 pop 出 'rule_ids'
        #    如果前端没传，默认为空列表
        rule_ids = validated_data.pop('rule_ids', [])

        # 2. 【核心修正】同样，从验证数据中 pop 出 'selected_schemas'
        #    因为有 source 映射，它在 validated_data 里的 key 是小写的 'selected_schemas'
        selected_schemas_data = validated_data.pop('selected_schemas', [])
        repeat_child_codes = validated_data.pop('repeat_charging_child_codes', [])
        repeat_pairs = validated_data.pop('repeat_charging_pairs', [])
        validated_data['mdc_org_cd'] = (
            str(validated_data.get('mdc_org_cd') or getattr(settings, 'SOURCE_MDC_ORG_CD', '')).strip()
        )

        # 3. 现在 validated_data 里只剩下 Task 模型可以直接接受的字段
        task = Task.objects.create(**validated_data)

        # 4. 【核心修正】手动为新创建的 task 对象的 selected_schemas 字段赋值
        task.selected_schemas = selected_schemas_data
        task.repeat_charging_child_codes = repeat_child_codes
        task.repeat_charging_pairs = repeat_pairs

        # 5. 如果有 rule_ids，就设置多对多关系
        if rule_ids:
            task.rules.set(rule_ids)

        # 6. 【核心修正】显式地调用 save() 来确保所有字段都被写入数据库
        #    这会同时保存 selected_schemas 和多对多关系
        task.save()

        return task
