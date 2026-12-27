from rest_framework import serializers
from engine.rule_compat import effective_code, entry_problem

from .models import Rule


class RuleSerializer(serializers.ModelSerializer):
    enabled = serializers.BooleanField(source='status', required=False)
    logicExpression = serializers.CharField(
        source='logic_expression',
        required=False,
        allow_blank=True,
    )
    drugName = serializers.CharField(source='drug_name', allow_blank=True)
    # Deployed task-result pages still read rule.drug_name. Keep the camelCase
    # API and this read-only alias so existing results display without rebuilding
    # the offline frontend or altering stored violation evidence.
    drug_name = serializers.CharField(read_only=True)
    ruleId = serializers.CharField(source='rule_id', required=False)

    class Meta:
        model = Rule
        fields = [
            'id',
            'drugName',
            'drug_name',
            'ruleId',
            'description',
            'logicExpression',
            'enabled',
            'type',
            'rule_code',
            'created_at',
            'updated_at',
        ]

    @staticmethod
    def _has_rule_code(value):
        if value is None:
            return False
        return bool(str(value).strip())

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if 'rule_code' in data:
            code = effective_code(instance)
            if code != instance.rule_code:
                data['rule_code'] = code
                data['code_source'] = 'runtime_compatibility'
        return data

    def to_internal_value(self, data):
        data = data.copy()
        if 'drug_name' in data and 'drugName' not in data:
            data['drugName'] = data.pop('drug_name')
        if 'rule_id' in data and 'ruleId' not in data:
            data['ruleId'] = data.pop('rule_id')
        if 'logic_expression' in data and 'logicExpression' not in data:
            data['logicExpression'] = data.pop('logic_expression')
        if 'status' in data and 'enabled' not in data:
            data['enabled'] = data.pop('status')
        if 'ruleCode' in data and 'rule_code' not in data:
            data['rule_code'] = data.pop('ruleCode')
        if self.instance is None and not data.get('ruleId'):
            from django.utils import timezone

            data['ruleId'] = f"R-{timezone.now().strftime('%Y%m%d%H%M%S%f')}"
        if self.instance is None:
            data.setdefault('logicExpression', '')
            data.setdefault('enabled', False)
        return super().to_internal_value(data)

    def validate(self, attrs):
        attrs = super().validate(attrs)

        next_status = attrs.get('status')
        if next_status is None and self.instance is not None:
            next_status = self.instance.status

        next_rule_code = attrs.get('rule_code')
        if next_rule_code is None and self.instance is not None:
            next_rule_code = effective_code(self.instance)

        if 'rule_code' in attrs and self._has_rule_code(next_rule_code):
            try:
                compile(next_rule_code, '<rule>', 'exec')
            except SyntaxError as exc:
                raise serializers.ValidationError({
                    'rule_code': f'执行代码语法错误（第 {exc.lineno} 行）：{exc.msg}',
                }) from exc

        if next_status and not self._has_rule_code(next_rule_code):
            raise serializers.ValidationError({
                'enabled': '规则未生成执行代码，无法启用',
            })
        if next_status and ('rule_code' in attrs or 'status' in attrs):
            # Legacy installations also use RuleExecutor(record, current_item).
            problem = entry_problem(next_rule_code, allow_item=not Rule._meta.get_field('is_deleted').concrete)
            if problem:
                raise serializers.ValidationError({'rule_code': problem})

        return attrs


class RuleChoiceSerializer(RuleSerializer):
    # Read-only rule selection and result lists need no executable code.
    class Meta(RuleSerializer.Meta):
        fields = ('id', 'drugName', 'drug_name', 'ruleId', 'description', 'enabled', 'type')
