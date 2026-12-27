"""Compatibility entry point for deployments that already use the read-only check."""
from collections import Counter

from django.core.management.base import BaseCommand, CommandError

from tasks.audit_checks import case_checks, rule_checks
from tasks.models import Task


class Command(BaseCommand):
    help = '只读检查任务的实际执行代码和字段覆盖。页面可直接导出相同的核查结果。'

    def add_arguments(self, parser):
        parser.add_argument('--task-id', type=int, required=True)
        parser.add_argument('--cases', action='store_true', help='同时统计本任务三医缓存字段。')

    def handle(self, *args, **opts):
        try:
            task = Task.objects.get(pk=opts['task_id'])
        except Task.DoesNotExist:
            raise CommandError('找不到指定任务。') from None
        self.stdout.write(f'只读核验任务 {task.pk}，数据源 {task.get_data_source_display()}。')
        checks = list(rule_checks(task))
        for check in checks:
            if check.failed:
                for d in check.diagnostics:
                    self.stdout.write(f"需处理 {check.rule.rule_id}  {d['message']}")
            elif check.repaired:
                self.stdout.write(f'{check.rule.rule_id}  静态检查通过（{check.source}）')
        errors = sum(row.failed for row in checks)
        repaired = sum(row.repaired for row in checks)
        self.stdout.write(f'检查 {len(checks)} 条，运行时修复 {repaired} 条，需处理 {errors} 条。')
        if opts['cases']:
            if task.data_source != Task.DataSource.HAINAN_EMR:
                raise CommandError('只支持海南三医任务缓存。')
            stats = Counter()
            for _ in case_checks(task, stats):
                pass
            self.stdout.write(f'计划 {len(task.hospitalization_ids)} 例，按病例统计，单个字段至少有一行有效。')
            for name, count in stats.items():
                self.stdout.write(f'{name}  {count} 例')
            if not stats['缓存可读']:
                self.stdout.write('未读到有效缓存，无法核对字段。')
        if not checks or errors:
            raise CommandError('任务无可检查规则或存在待核对代码。请先核对上方规则编号。')
        self.stdout.write('静态检查通过。实际审核情况以重新执行后的病例问题为准。')
