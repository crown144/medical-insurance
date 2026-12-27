from django.core.management.base import BaseCommand, CommandError

from engine.split_admission import SPLIT_RULE_CODE, SPLIT_RULE_ID, SPLIT_TYPE
from rules.models import Rule


class Command(BaseCommand):
    help = '安装分解住院 Python 规则，保留已存在的规则代码和启停状态。'

    def handle(self, *args, **options):
        rule, created = Rule.objects.get_or_create(
            rule_id=SPLIT_RULE_ID,
            defaults={
                'type': SPLIT_TYPE, 'status': True, 'rule_code': SPLIT_RULE_CODE,
                'drug_name': '同院同诊断15日内再次入院',
                'description': (
                    '比对任务内同一患者同院的住院记录，后次入院晚于前次出院，'
                    '两次入院相差不足15个自然日，门诊西医诊断及疾病编码前三位相同。'
                    '排除后次入院方式为2、C类和N18编码及肿瘤、白血病、新生儿、高危儿。'
                    '仅提示疑似分解住院，需结合诊疗过程复核。'
                ),
            },
        )
        if rule.type != SPLIT_TYPE:
            raise CommandError(f'规则编号 {SPLIT_RULE_ID} 已被其他类型占用，未覆盖。')
        state = '已安装' if created else '已存在，保留原定义'
        if rule.is_deleted or not rule.status or not rule.rule_code.strip():
            state += '，当前已删除、停用或缺少执行代码，需在规则库核实'
        self.stdout.write(f'{SPLIT_TYPE} {SPLIT_RULE_ID} {state}。')
