"""Pre-flight checks for historical inspection replay."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict, Iterable, List

from django.conf import settings

from cases.models import Case
from rules.models import Rule
from rules.services.binding_resolver import TRACEABLE_ALIAS_GROUPS

READY = 'ready'
CASE_UNAVAILABLE = 'case_unavailable'
RULE_UNAVAILABLE = 'rule_unavailable'
CASE_AND_RULE_UNAVAILABLE = 'case_and_rule_unavailable'

READINESS_REASONS = {
    READY: 'The referenced case and an executable rule are available.',
    CASE_UNAVAILABLE: 'The referenced hospitalization record is not available in the demo dataset.',
    RULE_UNAVAILABLE: 'No matching executable rule is available in the Rule Library.',
    CASE_AND_RULE_UNAVAILABLE: 'The referenced case and a matching executable rule are unavailable.',
}


@dataclass(frozen=True)
class ReplayReadiness:
    record_id: int
    hospitalization_no: str
    status: str
    reason: str
    rule_ids: List[int]

    def as_dict(self) -> Dict[str, object]:
        return {'recordId': self.record_id, 'hospitalizationNo': self.hospitalization_no, 'status': self.status, 'reason': self.reason, 'ruleIds': self.rule_ids}


def demo_case_available(hospitalization_no: str) -> bool:
    """Match the local-demo lookup order without fetching external production data."""
    identifier = str(hospitalization_no or '').strip()
    if not identifier:
        return False
    if Case.objects.filter(hospitalization_id=identifier).exists():
        return True
    return os.path.exists(os.path.join(settings.BASE_DIR, 'mock_patient_data', f'{identifier}.json'))


def _rule_matches_record(record, rule: Rule) -> bool:
    """Conservative rule-scope match for replay planning.

    Category equality alone is deliberately insufficient: several rule-library
    entries can share a category, and running all of them would make a replay
    broader than the historical finding that selected it.
    """
    # Keep this import local: alignment also calls readiness when it constructs
    # comparison rows, so importing it at module load time would be circular.
    from .alignment import canonical_category, normalize_text, text_similarity
    historical = ' '.join(filter(None, [record.issue_category, record.issue_description]))
    rule_text = ' '.join(filter(None, [rule.type, rule.drug_name, rule.description]))
    historical_category = canonical_category(historical)
    rule_category = canonical_category(rule_text)
    historical_normalized = normalize_text(historical)
    target_normalized = normalize_text(rule.drug_name)
    if target_normalized and target_normalized in historical_normalized:
        return True
    # Reuse the compiler's traceable bilingual aliases.  This permits a
    # historical English finding to select its Chinese Rule Library object
    # without broadening matching to every rule in the same category.
    for aliases in TRACEABLE_ALIAS_GROUPS:
        normalized_aliases = [normalize_text(alias) for alias in aliases]
        if target_normalized not in normalized_aliases:
            continue
        if any(alias and alias in historical_normalized for alias in normalized_aliases):
            return True
    # A textual match can still associate non-medication rules, where the
    # constraint object appears in the rule description rather than drug_name.
    similarity = text_similarity(historical_normalized, normalize_text(rule_text))
    if similarity >= 0.45:
        return True
    # A category-only match is allowed only when it identifies exactly one
    # rule elsewhere in executable_rules_for_record.
    return False


def executable_rules_for_record(record, rules: Iterable[Rule]) -> List[Rule]:
    rules = [rule for rule in rules if rule.status and str(rule.rule_code or '').strip()]
    explicit = [rule for rule in rules if _rule_matches_record(record, rule)]
    if explicit:
        return explicit
    from .alignment import canonical_category
    historical = ' '.join(filter(None, [record.issue_category, record.issue_description]))
    category = canonical_category(historical)
    category_matches = [
        rule for rule in rules
        if category and canonical_category(' '.join(filter(None, [rule.type, rule.drug_name, rule.description]))) == category
    ]
    return category_matches if len(category_matches) == 1 else []


def assess_replay_readiness(records, rules: Iterable[Rule]) -> List[ReplayReadiness]:
    executable_rules = list(rules)
    checks: List[ReplayReadiness] = []
    for record in records:
        case_ok = demo_case_available(record.hospitalization_no)
        candidates = executable_rules_for_record(record, executable_rules)
        if case_ok and candidates:
            state = READY
        elif case_ok:
            state = RULE_UNAVAILABLE
        elif candidates:
            state = CASE_UNAVAILABLE
        else:
            state = CASE_AND_RULE_UNAVAILABLE
        checks.append(ReplayReadiness(record.id, record.hospitalization_no, state, READINESS_REASONS[state], [rule.id for rule in candidates]))
    return checks


def readiness_summary(checks: Iterable[ReplayReadiness]) -> Dict[str, int]:
    rows = list(checks)
    return {'historicalRecords': len(rows), 'ready': sum(row.status == READY for row in rows), 'unavailable': sum(row.status != READY for row in rows)}
