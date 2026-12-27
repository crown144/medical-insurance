# results/serializers.py (完整最终版)

from rest_framework import serializers
from engine.split_admission import HAINAN_BASIS, show_hainan_rule
from .models import Result, Highlight
from rules.serializers import RuleChoiceSerializer, RuleSerializer # 确保从 rules app 导入

class HighlightSerializer(serializers.ModelSerializer):
    """
    这个 Serializer 负责将 Highlight 对象转换为 JSON。
    """
    class Meta:
        model = Highlight
        # 我们只需要这两个字段给前端
        fields = ['field_path', 'highlighted_text']

class ResultSerializer(serializers.ModelSerializer):
    """
    这个 Serializer 负责将 Result 对象转换为 JSON。
    """
    # 嵌套序列化关联的 Rule 对象
    rule = RuleSerializer(read_only=True)
    
    # --- 核心修正点：在这里嵌套序列化 Highlight 对象 ---
    # 'highlights' 这个名字必须和 Highlight 模型中 ForeignKey 的 related_name 一致
    # 我们之前在 models.py 里定义了 related_name='highlights'
    highlights = HighlightSerializer(many=True, read_only=True)
    hospitalization_ids = serializers.ReadOnlyField()

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if getattr(instance, 'feedback_code', None) and 'rule_code' in data['rule']:
            data['rule']['rule_code'] = instance.feedback_code
            data['rule']['code_source'] = 'task_feedback'
            data['has_feedback_code'] = True
        # Only label results produced by the new screening logic. Older stored
        # results continue to show the diagnostic basis used in their run.
        if HAINAN_BASIS in (instance.reason or ''):
            show_hainan_rule(data['rule'])
        return data

    class Meta:
        model = Result
        # 在 fields 列表里加入 'highlights'
        fields = [
            'id', 
            'task',  # Added task field
            'hospitalization_id', 'hospitalization_ids',
            'violation_item', 
            'reason', 
            'created_at', 
            'discharge_date', # Added discharge_date
            'rule', 
            'highlights' # <-- 确保 'highlights' 在这里
        ]


class ResultListSerializer(ResultSerializer):
    rule = RuleChoiceSerializer(read_only=True)

    class Meta(ResultSerializer.Meta):
        fields = ('id', 'task', 'hospitalization_id', 'hospitalization_ids', 'violation_item', 'reason',
                  'created_at', 'discharge_date', 'rule')
