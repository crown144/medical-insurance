from __future__ import annotations

import json
import re
from copy import deepcopy
from typing import Any

from .capability_catalog import get_capability


def _display_term(values, fallback):
    for value in values or []:
        text = str(value).strip()
        if text and not re.search(r'[\u4e00-\u9fff]', text):
            return text
    return fallback


def _canonical_constraint(binding):
    runtime = binding.get('runtime') or {}
    capability_id = binding.get('capability_id')
    if capability_id == 'charge_frequency_limit':
        return (
            'The total charged quantity for the audited charge item within any '
            f'{float(runtime["window_days"]):g}-day period must not exceed '
            f'{float(runtime["max_quantity"]):g}.'
        )
    if capability_id == 'charge_surcharge_limit':
        method = _display_term(runtime.get('method_match_values'), 'matching method surcharge')
        return (
            f'The {method} unit price must not exceed '
            f'{float(runtime["threshold"]):g} yuan.'
        )
    if capability_id == 'charge_same_day_relation':
        target = _display_term(runtime.get('target_match_values'), 'audited charge item')
        related = _display_term(runtime.get('related_match_values'), 'prohibited related item')
        return f'{target} and {related} are charged on the same day.'
    if capability_id == 'prior_first_line_ppi_exposure':
        return (
            'Before the first use of ilaprazole, the patient received at least '
            'one first-line PPI.'
        )
    return None


def reconcile_compilation_structure(atomic_constraints, logic_tree, constraint_bindings):
    """Canonicalize bound predicates and collapse duplicate executable checks."""
    atoms = deepcopy(atomic_constraints)
    bindings = deepcopy(constraint_bindings)
    atom_by_id = {str(atom['id']): atom for atom in atoms}
    corrections = []
    signatures = {}
    replacements = {}

    for binding in bindings:
        atomic_id = str(binding.get('atomic_constraint_id') or '')
        canonical = _canonical_constraint(binding)
        if canonical and atomic_id in atom_by_id:
            previous = atom_by_id[atomic_id].get('normalized_constraint')
            atom_by_id[atomic_id]['normalized_constraint'] = canonical
            binding['normalized_constraint'] = canonical
            binding['expected_condition'] = canonical
            if previous != canonical:
                corrections.append({
                    'type': 'predicate_semantics', 'atomic_id': atomic_id,
                    'from': previous, 'to': canonical,
                })
        if binding.get('status') != 'bound':
            continue
        runtime = deepcopy(binding.get('runtime') or {})
        runtime.pop('evidence_sources', None)
        signature = json.dumps(
            {'capability_id': binding.get('capability_id'), 'runtime': runtime},
            ensure_ascii=False, sort_keys=True, separators=(',', ':'),
        )
        if signature in signatures:
            replacements[atomic_id] = signatures[signature]
            corrections.append({
                'type': 'duplicate_execution_binding',
                'removed_atomic_id': atomic_id,
                'kept_atomic_id': signatures[signature],
            })
        else:
            signatures[signature] = atomic_id

    def rewrite(node):
        if isinstance(node, str):
            return replacements.get(node, node)
        operator, children = next(iter(node.items()))
        rewritten = [rewrite(child) for child in children]
        if operator in {'and', 'or'}:
            unique = []
            seen = set()
            for child in rewritten:
                marker = json.dumps(child, sort_keys=True)
                if marker not in seen:
                    seen.add(marker)
                    unique.append(child)
            if len(unique) == 1:
                return unique[0]
            rewritten = unique
        return {operator: rewritten}

    removed = set(replacements)
    return (
        [atom for atom in atoms if atom['id'] not in removed],
        rewrite(logic_tree),
        [binding for binding in bindings if binding.get('atomic_constraint_id') not in removed],
        corrections,
    )


def reconcile_logic_with_bindings(
    logic_tree: dict[str, Any] | str,
    constraint_bindings: list[dict[str, Any]],
) -> tuple[dict[str, Any] | str, list[dict[str, Any]]]:
    """Reconcile Boolean structure with catalog-declared predicate semantics.

    Semantic decomposition happens before execution binding, so the model does
    not yet know whether a leaf is an alternative eligibility branch or an
    independent compliance predicate. Capabilities may declare how parallel
    leaves of that capability combine. Only homogeneous, direct leaf groups
    are changed; mixed and nested clinical branches keep their original logic.
    """
    binding_by_atom = {
        str(binding.get('atomic_constraint_id')): binding
        for binding in constraint_bindings
        if isinstance(binding, dict) and binding.get('atomic_constraint_id')
    }
    corrections: list[dict[str, Any]] = []

    def required_operator(atom_ids: list[str]) -> str | None:
        declared: list[str] = []
        for atom_id in atom_ids:
            binding = binding_by_atom.get(atom_id)
            if not binding or binding.get('status') != 'bound':
                return None
            capability = get_capability(str(binding.get('capability_id') or ''))
            operator = (capability or {}).get('parallel_compliance_logic')
            if operator not in {'and', 'or'}:
                return None
            declared.append(operator)
        return declared[0] if declared and len(set(declared)) == 1 else None

    def walk(node: Any, path: str) -> Any:
        if isinstance(node, str):
            return node
        if not isinstance(node, dict) or len(node) != 1:
            return deepcopy(node)
        operator, operands = next(iter(node.items()))
        if not isinstance(operands, list):
            return deepcopy(node)
        reconciled = [walk(item, f'{path}.{operator}[{index}]') for index, item in enumerate(operands)]
        if operator in {'and', 'or'} and all(isinstance(item, str) for item in reconciled):
            required = required_operator(reconciled)
            if required and required != operator:
                corrections.append({
                    'path': path,
                    'from': operator,
                    'to': required,
                    'atomic_ids': list(reconciled),
                    'reason': 'Catalog-declared parallel compliance semantics.',
                })
                operator = required
        return {operator: reconciled}

    return walk(logic_tree, 'root'), corrections
