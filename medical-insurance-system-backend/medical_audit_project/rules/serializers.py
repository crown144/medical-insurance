from rest_framework import serializers

from .models import Rule


ILAPRAZOLE_DESCRIPTION = '限有十二指肠溃疡、反流性食管炎诊断患者的二线用药。'
ILAPRAZOLE_DESCRIPTION_EN = (
    'Limited to second-line treatment for patients diagnosed with '
    'duodenal ulcer or reflux esophagitis.'
)


class RuleSerializer(serializers.ModelSerializer):
    enabled = serializers.BooleanField(source='status', required=False)
    logicExpression = serializers.CharField(
        source='logic_expression',
        required=False,
        allow_blank=True,
    )
    drugName = serializers.CharField(source='drug_name', allow_blank=True)
    ruleId = serializers.CharField(source='rule_id', required=False)
    drugNameEnglish = serializers.SerializerMethodField()
    descriptionEnglish = serializers.SerializerMethodField()

    class Meta:
        model = Rule
        fields = [
            'id',
            'drugName',
            'drugNameEnglish',
            'ruleId',
            'description',
            'descriptionEnglish',
            'logicExpression',
            'enabled',
            'type',
            'rule_code',
            'created_at',
            'updated_at',
        ]

    def _import_translation(self, rule, key):
        """Reuse the English gloss stored with the originating ExtractedRule."""
        from rule_import.models import ExtractedRule

        cache = getattr(self, '_import_translation_cache', {})
        if rule.rule_id not in cache:
            extracted = (
                ExtractedRule.objects.filter(imported_rule_id=rule.rule_id)
                .only('source')
                .order_by('-id')
                .first()
            )
            cache[rule.rule_id] = extracted.source if extracted else {}
            self._import_translation_cache = cache
        return str((cache[rule.rule_id] or {}).get(key) or '')

    def get_drugNameEnglish(self, obj):
        return self._import_translation(obj, 'constrained_object_en')

    def get_descriptionEnglish(self, obj):
        is_current_ilaprazole_description = (
            obj.drug_name == '艾普拉唑'
            and obj.description.rstrip('。') == ILAPRAZOLE_DESCRIPTION.rstrip('。')
        )
        if is_current_ilaprazole_description:
            return ILAPRAZOLE_DESCRIPTION_EN
        return self._import_translation(obj, 'constraint_value_en')

    @staticmethod
    def _has_rule_code(value):
        if value is None:
            return False
        return bool(str(value).strip())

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
            data.setdefault('enabled', True)
        return super().to_internal_value(data)

    def validate(self, attrs):
        attrs = super().validate(attrs)

        next_status = attrs.get('status')
        if next_status is None and self.instance is not None:
            next_status = self.instance.status

        next_rule_code = attrs.get('rule_code')
        if next_rule_code is None and self.instance is not None:
            next_rule_code = self.instance.rule_code

        if next_status and not self._has_rule_code(next_rule_code):
            raise serializers.ValidationError({
                'enabled': '规则未生成执行代码，无法启用',
            })

        return attrs
