"""Read-only diagnostic for the visit lookup running in the audit worker."""

from collections import Counter
from contextlib import closing, nullcontext

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from cases.hainan import hainan_case_cache_key, validate_hainan_audit_case
from cases.models import Case
from data_adapter import emr_db
from engine.split_admission import HAINAN_BASIS, VisitSourceError, load_visits, split_contexts, split_fields, visit_source
from tasks.models import Task
from tasks.rule_versions import task_rules_with_code
from engine.split_admission import SPLIT_TYPE
from engine.split_history import HistoryReview


class Command(BaseCommand):
    help = '只读检查分解住院数据。三医任务仅核对导出病历，不输出个人信息。'

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group()
        group.add_argument('--task-id', type=int, help='按已有任务的病历来源和住院号检查')
        group.add_argument('--hainan', action='store_true', help='检查海南三医病历导出表的结构和读取权限')
        group.add_argument('--legacy', action='store_true', help='检查原始医疗库就诊表的结构和读取权限')
        parser.add_argument('--verify-cases', action='store_true',
                            help='按任务缓存和当前补读逻辑检查配对条件，不执行规则或写入结果')

    def handle(self, *args, **options):
        task_id = options['task_id']
        hainan = not options['legacy']
        if options['verify_cases'] and task_id is None:
            raise CommandError('--verify-cases 需指定 --task-id。')
        if task_id is not None:
            try:
                task = Task.objects.only('data_source', 'mdc_org_cd', 'hospitalization_ids', 'dss_nm').get(pk=task_id)
            except Task.DoesNotExist:
                raise CommandError('未找到指定任务。') from None
            hainan = task.data_source == Task.DataSource.HAINAN_EMR
            org = (task.mdc_org_cd or getattr(settings, 'SOURCE_MDC_ORG_CD', '') or '').strip()
            ids = list(dict.fromkeys(str(key).strip() for key in task.hospitalization_ids if key))
            if not org or not ids:
                raise CommandError('任务缺少医疗机构代码或住院号。')
            if hainan or options['verify_cases']:
                self.verify_cases(task, ids, org, hainan, live=hainan and not options['verify_cases'])
                return
        if hainan:
            try:
                with emr_db.hainan_emr_cursor() as cursor:
                    cursor.execute('SELECT mdc_org_cd, inhos_no, dss_nm, dscg_tm, json_content '
                                   'FROM record_store_medicalrecordexport LIMIT 0')
            except Exception:
                raise CommandError('海南三医病历导出表不可读，请检查连接和字段权限。') from None
            self.stdout.write('海南三医病历导出表可读。分解住院只使用病历 JSON。')
            return
        try:
            source = visit_source()
        except VisitSourceError as exc:
            raise CommandError(str(exc)) from None
        self.stdout.write(f'{source.label} {source.table} 可查询，缺列 {source.columns.count("NULL")} 个。'
                          '本次仅检查主库，按实际病例核对请用 --task-id 任务编号 --verify-cases。')
        if task_id is None:
            return

        rows, errors = load_visits(source, org, ids, ids_only=True)
        self.stdout.write(
            f'共 {len(ids)} 个住院号，匹配 {len(rows)} 个，未匹配 {len(ids) - len(rows) - len(errors)} 个，'
            f'查询失败 {len(errors)} 个。匹配仅表示找到就诊记录，未执行规则。'
        )
        if errors:
            raise CommandError(''.join(dict.fromkeys(errors.values())))
        if not rows:
            raise CommandError('请核对机构代码与 fixmedins_code、住院号与 ipt_otp_no 的对应关系。')

    def verify_cases(self, task, ids, org, hainan, *, live):
        # The normal preview and audit accessors may write to the cache.
        snapshots = {}
        for key in ids:
            try:
                if live:
                    record = emr_db.get_hainan_emr_record(org, key, dss_nm=task.dss_nm or None)
                else:
                    pk = hainan_case_cache_key(task, key) if hainan else f'{org}:{key}'
                    record = Case.objects.filter(pk=pk).values_list('json_content', flat=True).first()
                if hainan:
                    validate_hainan_audit_case(record)
            except emr_db.HainanEmrError:
                continue
            if isinstance(record, dict) and record and not record.get('error'):
                snapshots[key] = split_fields(record, org, hainan=hainan)
        issues = Counter()
        pairs = 0
        if hainan and live:
            rules = [r for r in task_rules_with_code(task) if r.type == SPLIT_TYPE and not r.is_deleted]
            review = HistoryReview(snapshots, org, ids, rules)
        else:
            review = None
        with closing(review) if review else nullcontext():
            checks = review.contexts() if review else split_contexts(
                snapshots, org, hainan=hainan, anchors=snapshots if hainan else None,
            )
            for _, error, contexts in checks:
                if error:
                    issues[error] += 1
                pairs += sum(1 for _ in contexts)
            if review:
                self.stdout.write(review.summary(evaluated=False))
            elif hainan:
                self.stdout.write('仅检查任务内缓存，不包含任务外历史。')
        if hainan:
            self.stdout.write(f'海南三医病历库，仅使用导出病历，{HAINAN_BASIS}。')
        label = '可用导出病历' if live else '可用缓存'
        self.stdout.write(
            f'共 {len(ids)} 个住院号，{label} {len(snapshots)} 个，'
            f'就诊信息未核实 {sum(issues.values())} 个，同人同院候选 {pairs} 对。'
            '未执行违规判定，未更新缓存或审核结果。'
        )
        for message, count in issues.most_common():
            self.stdout.write(f'{count} 例  {message}')
        if len(snapshots) != len(ids) or issues:
            raise CommandError('部分病历或就诊信息不可用，详见汇总。')
