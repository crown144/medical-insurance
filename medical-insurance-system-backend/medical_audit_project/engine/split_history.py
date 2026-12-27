"""Read-only, task-anchored history lookup for Hainan split-admission audits."""
from collections import defaultdict
from datetime import datetime, timedelta
import json
import re
from tempfile import SpooledTemporaryFile

from data_adapter import emr_db
from .split_admission import HAINAN_SPLIT_RULE_CODE, _resolve_hainan, _time, split_contexts, split_fields


def _lookback(rules):
    # The standard comparison uses two admission dates, not the length of the
    # post-discharge gap. A previous discharge cannot predate its own admission.
    # Do not silently truncate a wider feedback/custom rule to the default window.
    template = HAINAN_SPLIT_RULE_CODE.strip()
    days = 15
    for rule in rules:
        code = (rule.rule_code or '').strip().replace('\r\n', '\n')
        bound = re.search(r'\bdays >= ([1-9]\d{0,3})\b', code)
        if not bound or code != template.replace('days >= 15', bound[0]):
            return None
        days = max(days, int(bound[1]))
    return days


def _windows(starts, days):
    # Merge overlapping windows so a batch of 500 visits on the same day
    # causes a single history lookup. Each requested visit belongs to one batch.
    batch = []
    low = high = None
    for key in sorted(starts, key=starts.get):
        midnight = datetime.combine(starts[key].date(), datetime.min.time())
        begin = midnight - timedelta(days=days - 1) if days else None
        if batch and begin and begin > high:
            yield low, high, batch
            batch = []
        if not batch:
            low = begin
        batch.append(key)
        high = midnight + timedelta(days=1)
    if batch:
        yield low, high, batch


class HistoryReview:
    """Keep history out of task input and ordinary audits. Count unique patients and pairs."""
    def __init__(self, snapshots, org, requested, rules):
        self.org = org
        self.anchors = snapshots
        self.requested = set(map(str, requested))
        self.days = _lookback(rules)
        self.rows = dict(snapshots)
        self.versions = {}
        self.ambiguous = set()
        self.errors = {}
        self.history_for = defaultdict(set)
        self.patient_keys = {}
        self.returning = set()
        self.within_15 = set()
        self.hit_pairs = set()
        self.pairs = 0
        self.external = set()
        self.failed = set()
        self.positions = {}
        self.documents = SpooledTemporaryFile(max_size=4 * 1024 * 1024, mode='w+b')

    def close(self):
        self.documents.close()

    def document(self, key):
        offset, size = self.positions[key]
        self.documents.seek(offset)
        return json.loads(self.documents.read(size))

    def _store(self, key, row, document, affected):
        self.history_for[key].update(affected)
        if key in self.ambiguous:
            self.rows[key] = dict(row, _problem='同一历史住院号存在多份就诊信息不一致的病历。')
            return
        if key in self.rows:
            return
        self.rows[key] = row
        if not row['_problem']:
            data = json.dumps(document, ensure_ascii=False).encode()
            self.positions[key] = (self.documents.tell(), len(data))
            self.documents.write(data)

    def _identifiers(self, keys):
        # A visit may supply the missing certificate for an admission that only
        # has a patient ID. Only use verified, non-conflicting bridges.
        aliases = defaultdict(set)
        identities = {}
        for key, row, problem in _resolve_hainan(self.rows, self.org):
            if problem:
                continue
            identity = identities[key] = row['_identity']
            if row['_patient_id'] and row['_patient_id'] != key:
                aliases[identity].add(row['_patient_id'])
        patients, certs = defaultdict(set), defaultdict(set)
        for key in keys:
            identity = identities.get(key)
            if identity is None:
                continue
            for patient in aliases[identity]:
                patients[patient].add(key)
            if identity[0] == 'cert':
                certs[identity[1]].add(key)
        return patients, certs

    def _read(self, starts, begin, end, keys, depth=0):
        try:
            seen_patients, seen_certs = set(), set()
            # At most ID -> certificate -> other IDs for that certificate.
            for _ in range(3):
                patients, certs = self._identifiers(keys)
                new_patients = patients.keys() - seen_patients
                new_certs = certs.keys() - seen_certs
                if not new_patients and not new_certs:
                    break
                seen_patients.update(new_patients)
                seen_certs.update(new_certs)
                rows = emr_db.iter_hainan_history(
                    self.org, begin, end, new_patients, new_certs, include_undated=True,
                    exclude_ids=self.requested | self.rows.keys(),
                )
                for key, document in rows:
                    if key in self.requested:
                        continue
                    if not key or len(key) > 100 or not isinstance(document, dict):
                        raise emr_db.HainanEmrError('历史病历无法核实。')
                    previous = split_fields(document, self.org, hainan=True)
                    # Compare all versions before filtering on identity or time.
                    if self.versions.setdefault(key, previous) != previous:
                        self.ambiguous.add(key)
                        if key in self.rows:
                            self._store(key, previous, document, ())
                    if previous['fixmedins_code'] != self.org:
                        continue
                    matches = patients.get(previous['_patient_id'], set()) | certs.get(previous['certno'], set())
                    start = _time(previous['adm_time'])
                    finish = _time(previous['dscg_time'])
                    affected = {
                        visit for visit in matches
                        if (not start or start <= starts[visit])
                        and (not finish or finish.date() <= starts[visit].date())
                        and (not start or not self.days or (starts[visit].date() - start.date()).days < self.days)
                    }
                    if affected:
                        self._store(key, previous, document, affected)
        except emr_db.HainanEmrError:
            # A partial read never counts as a completed negative check. Keep
            # any verified pairs and retry smaller groups independently.
            if depth < 2 and len(keys) > 1:
                cut = len(keys) // 2
                for subset in (keys[:cut], keys[cut:]):
                    for lo, hi, part in _windows({k: starts[k] for k in subset}, self.days):
                        self._read(starts, lo, hi, part, depth + 1)
            else:
                self.failed.update(keys)
                for key in keys:
                    self.errors[key] = '三医历史住院回查未完成，已保留可核实的配对，请核对导出表及连接后重试。'

    def contexts(self):
        """Yield exactly one check per task visit, even when history is incomplete."""
        keys = {}
        for _ in split_contexts(self.anchors, self.org, hainan=True, anchors=(), patient_keys=keys):
            pass
        starts = {k: _time(self.anchors[k]['adm_time']) for k in keys}
        for begin, end, batch in _windows(starts, self.days):
            self._read(starts, begin, end, batch)

        # Resolve identities again with the history included. This catches
        # conflicting certificates as well as aliases spanning multiple visits.
        combined = split_contexts(self.rows, self.org, hainan=True, anchors=self.anchors,
                                  patient_keys=self.patient_keys)
        # All unusable rows are yielded before grouped pairs. Attribute a bad
        # history row only to the affected, selected admissions.
        for key, problem, pairs in combined:
            if key not in self.anchors:
                if problem:
                    for target in self.history_for[key]:
                        self.errors.setdefault(target, '三医前次住院无法核实。' + problem)
                continue
            if problem:
                self.errors[key] = problem
            yield key, self.errors.get(key), self._count(key, pairs)

    def _count(self, key, pairs):
        for ctx in pairs:
            previous = ctx['前次住院']['住院号']
            identity = self.patient_keys[key]
            self.pairs += 1
            self.returning.add(identity)
            if previous not in self.anchors:
                self.external.add(previous)
            if ctx['前次已出院'] and ctx['入院相隔天数'] < 15:
                self.within_15.add(identity)
            yield ctx

    def summary(self, *, evaluated=True):
        patients = {self.patient_keys[k] for k in self.anchors if k in self.patient_keys}
        by_cert = sum(kind == 'cert' for kind, _ in patients)
        text = (
            f'三医历史回查完成 {len((self.anchors.keys() & self.patient_keys.keys()) - self.errors.keys())}'
            f'/{len(self.requested)} 例。可核实的患者共 {len(patients)} 人'
            f'（证件号 {by_cert} 人、仅患者 ID {len(patients) - by_cert} 人）。'
            f'任务外前次住院 {len(self.external)} 例，同人同院候选 {self.pairs} 对，'
            f'多次住院 {len(self.returning)} 人，两次入院相差不足 15 天且前次已出院 {len(self.within_15)} 人。'
        )
        if evaluated:
            hits = {self.patient_keys[k] for _, k in self.hit_pairs}
            text += f'疑似分解住院 {len(hits)} 人、{len(self.hit_pairs)} 对。'
        if self.failed:
            text += f'历史查询失败 {len(self.failed)} 例，统计仅含已核实的记录。'
        elif not self.pairs:
            text += '未形成可比较的住院对，请核实同院历史覆盖范围及患者标识能否跨次关联。'
        return text
