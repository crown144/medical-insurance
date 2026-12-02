from __future__ import annotations

import ast
import json
import os
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx
from django.conf import settings
from openai import OpenAI

from .binding_resolver import materialize_binding, resolve_bindings
from .capability_catalog import CAPABILITY_CATALOG
from .deterministic_compiler import compile_rule, validate_generated_code
from .llm_binding_resolver import request_binding_plan
from .logic_reconciler import (
    reconcile_compilation_structure,
    reconcile_logic_with_bindings,
)
from .semantic_decomposer import (
    SYSTEM_PROMPT,
    build_messages,
    expand_supported_compound_atoms,
    ensure_supported_policy_constraints,
    fallback_decomposition,
    ground_source_spans,
    has_supported_fallback,
    parse_decomposition,
    render_logic_expression,
)


TEMP_DISABLE_LLM_ENV = 'AGENTA_DISABLE_LLM_TEST'
APPROVED_AUDIT_FUNCTIONS = {
    'get_val', 'filter_list', 'calc_numeric_stats', 'calc_date_interval_stats',
    'calc_stats', 'list_contains',
    'is_compare', 'llm_bool', 'submit_result', 'execute_compiled_plan',
    'charge_same_day', 'charge_frequency_limit', 'charge_surcharge_limit',
    'medication_sequence',
    'diagnosis_concept_match',
}
SAFE_BUILTINS = {
    'all', 'any', 'bool', 'dict', 'enumerate', 'float', 'int', 'len',
    'list', 'max', 'min', 'range', 'set', 'str', 'sum',
}

LLM_AVAILABILITY_ERROR_NAMES = {
    'APIConnectionError', 'APITimeoutError', 'InternalServerError',
    'RateLimitError', 'ServiceUnavailableError',
}


def _is_llm_availability_error(exc: Exception) -> bool:
    return (
        isinstance(exc, (
            ConnectionError, TimeoutError,
            httpx.NetworkError, httpx.TimeoutException,
        ))
        or exc.__class__.__name__ in LLM_AVAILABILITY_ERROR_NAMES
    )


@dataclass
class AgentAGenerationResult:
    rule_text: str
    system_prompt: dict[str, Any]
    tool_schema: list[str]
    generated_code: str
    validation: dict[str, Any]
    rule_snapshot: dict[str, Any]
    irr: dict[str, str]
    atomic_constraints: list[dict[str, str]]
    logic_tree: dict[str, Any] | str
    logical_expression: str
    applicability_binding: dict[str, Any]
    constraint_bindings: list[dict[str, Any]]
    execution_bindings: list[dict[str, Any]]
    binding_source: str
    binding_validation: dict[str, Any]
    raw_output: str | None = None
    finish_reason: str | None = None


class AgentAService:
    """Compile an existing Rule through decomposition, binding, and templates."""

    @classmethod
    def _llm_config(cls) -> dict[str, Any]:
        return {
            'base_url': cls._normalize_base_url(
                getattr(settings, 'RULE_COMPILE_LLM_BASE_URL', 'https://dashscope.aliyuncs.com/compatible-mode/v1'),
            ),
            'model': getattr(settings, 'RULE_COMPILE_LLM_MODEL', 'qwen3.5-flash'),
            'api_key': getattr(settings, 'RULE_COMPILE_LLM_API_KEY', '') or '',
            'max_tokens': int(getattr(settings, 'RULE_COMPILE_LLM_MAX_TOKENS', 6000)),
            'timeout': int(getattr(settings, 'RULE_COMPILE_LLM_TIMEOUT', 120)),
            'trust_env': bool(getattr(settings, 'RULE_COMPILE_LLM_TRUST_ENV', False)),
        }

    @staticmethod
    def _normalize_base_url(base_url: str) -> str:
        base_url = (base_url or '').strip().rstrip('/')
        parsed = urlparse(base_url)
        if parsed.scheme and parsed.netloc and parsed.path in {'', '/'}:
            return f'{base_url}/v1'
        return base_url

    @classmethod
    def is_temp_llm_disabled(cls) -> bool:
        return os.environ.get(TEMP_DISABLE_LLM_ENV, '').strip().lower() in {'1', 'true', 'yes', 'on'}

    @classmethod
    def _create_client(cls) -> tuple[OpenAI, str]:
        config = cls._llm_config()
        if not config['api_key']:
            raise ValueError('RULE_COMPILE_LLM_API_KEY is not configured.')
        http_client = httpx.Client(timeout=config['timeout'], trust_env=config['trust_env'])
        client = OpenAI(
            api_key=config['api_key'],
            base_url=config['base_url'],
            timeout=config['timeout'],
            http_client=http_client,
        )
        return client, config['model']

    @classmethod
    def build(
        cls,
        rule_text: str = '',
        irr: dict[str, str] | None = None,
    ) -> AgentAGenerationResult:
        fixed_irr = cls._normalize_irr(irr, rule_text)
        finish_reason = 'stop'
        client = None
        model = ''
        semantic_llm_available = False

        if cls.is_temp_llm_disabled():
            decomposition = fallback_decomposition(fixed_irr)
            raw_output = 'Deterministic semantic fallback used because the LLM is disabled.'
            runtime_mode = 'deterministic_fallback'
            model_config = {'disabled': True, 'provider': 'deterministic_fallback'}
        else:
            try:
                client, model = cls._create_client()
                response = client.chat.completions.create(
                    model=model,
                    messages=build_messages(fixed_irr),
                    temperature=0,
                    max_tokens=cls._llm_config()['max_tokens'],
                    extra_body={'enable_thinking': False},
                )
            except Exception as exc:
                if not has_supported_fallback(fixed_irr) or not _is_llm_availability_error(exc):
                    raise
                decomposition = fallback_decomposition(fixed_irr)
                raw_output = None
                finish_reason = 'fallback'
                runtime_mode = 'llm_unavailable_fallback'
                model_config = {
                    'provider': 'deterministic_fallback',
                    'fallback_reason': exc.__class__.__name__,
                }
            else:
                semantic_llm_available = True
                choice = response.choices[0]
                raw_output = choice.message.content or ''
                finish_reason = choice.finish_reason or 'stop'
                try:
                    decomposition = parse_decomposition(raw_output)
                    runtime_mode = 'llm_semantic_decomposition'
                except (ValueError, TypeError, KeyError, json.JSONDecodeError):
                    if not has_supported_fallback(fixed_irr):
                        raise
                    decomposition = fallback_decomposition(fixed_irr)
                    runtime_mode = 'validated_semantic_fallback'
                model_config = {
                    'base_url': cls._llm_config()['base_url'],
                    'model': model,
                    'provider': 'aliyun_bailian_qwen',
                    'max_tokens': cls._llm_config()['max_tokens'],
                }

        decomposition = expand_supported_compound_atoms(decomposition)
        completed_decomposition = ensure_supported_policy_constraints(
            decomposition,
            fixed_irr,
        )
        if completed_decomposition != decomposition:
            runtime_mode = 'semantic_completeness_fallback'
        decomposition = completed_decomposition
        atoms = ground_source_spans(
            decomposition['atomic_constraints'],
            fixed_irr['constraint_condition'],
        )
        logic_tree = decomposition['logic_tree']
        binding_mode = str(
            getattr(settings, 'RULE_BINDING_MODE', 'hybrid')
        ).strip().lower()
        fallback_enabled = bool(
            getattr(settings, 'RULE_BINDING_FALLBACK_ENABLED', True)
        )
        if cls.is_temp_llm_disabled() or not semantic_llm_available:
            binding_mode = 'deterministic'

        llm_request = None
        if binding_mode != 'deterministic':
            llm_request = lambda: request_binding_plan(
                client,
                model,
                fixed_irr,
                atoms,
                logic_tree,
                max_tokens=int(
                    getattr(
                        settings,
                        'RULE_BINDING_LLM_MAX_TOKENS',
                        cls._llm_config()['max_tokens'],
                    )
                ),
            )
        binding_result = resolve_bindings(
            fixed_irr,
            atoms,
            logic_tree,
            mode=binding_mode,
            fallback_enabled=fallback_enabled,
            llm_request=llm_request,
        )
        applicability_binding = binding_result['applicability_binding']
        constraint_bindings = binding_result['constraint_bindings']
        binding_source = binding_result['binding_source']
        binding_validation = binding_result['binding_validation']
        atoms, logic_tree, constraint_bindings, structure_corrections = (
            reconcile_compilation_structure(
                atoms,
                logic_tree,
                constraint_bindings,
            )
        )
        logic_tree, logic_corrections = reconcile_logic_with_bindings(
            logic_tree,
            constraint_bindings,
        )

        if not binding_validation['valid']:
            generated_code = ''
            validation = {
                'valid': False,
                'errors': binding_validation['errors'],
            }
        else:
            try:
                generated_code = compile_rule(
                    logic_tree,
                    applicability_binding,
                    constraint_bindings,
                )
                validation = validate_generated_code(generated_code)
            except ValueError as exc:
                generated_code = ''
                validation = {'valid': False, 'errors': [str(exc)]}

        snapshot = {
            'matched_rule_id': None,
            'matched_description': fixed_irr['constraint_condition'],
            'generated_code_length': len(generated_code),
            'runtime_mode': runtime_mode,
            'runtime_label': 'Catalog-constrained binding and deterministic compilation',
            'llm_config': model_config,
            'binding_source': binding_source,
            'binding_mode': binding_mode,
            'logic_corrections': [*structure_corrections, *logic_corrections],
        }
        tools = sorted({
            binding['audit_function']
            for binding in [applicability_binding, *constraint_bindings]
            if binding['status'] == 'bound'
        } | {'get_val', 'submit_result'})
        public_applicability = {
            key: value
            for key, value in applicability_binding.items()
            if key != 'runtime'
        }
        public_constraints = [
            {key: value for key, value in binding.items() if key != 'runtime'}
            for binding in constraint_bindings
        ]
        compatibility_bindings = [
            {
                **public_applicability,
                'atomic_constraint_id': 'Applicability',
                'role': 'applicability',
            },
            *(
                {**binding, 'role': 'condition'}
                for binding in public_constraints
            ),
        ]
        return AgentAGenerationResult(
            rule_text=fixed_irr['constraint_condition'],
            system_prompt={'style': 'semantic_decomposition', 'prompt': SYSTEM_PROMPT},
            tool_schema=tools,
            generated_code=generated_code,
            validation=validation,
            rule_snapshot=snapshot,
            irr=fixed_irr,
            atomic_constraints=atoms,
            logic_tree=logic_tree,
            logical_expression=render_logic_expression(logic_tree),
            applicability_binding=public_applicability,
            constraint_bindings=public_constraints,
            execution_bindings=compatibility_bindings,
            binding_source=binding_source,
            binding_validation=binding_validation,
            raw_output=raw_output,
            finish_reason=finish_reason,
        )

    @classmethod
    def build_from_draft(cls, draft: dict[str, Any]) -> AgentAGenerationResult:
        """Compile an approved UI draft without asking the model to infer it again."""
        if not isinstance(draft, dict):
            raise ValueError('A structured compilation draft is required.')
        irr = cls._normalize_irr(draft.get('irr'), '')
        atoms = draft.get('atomic_constraints')
        logic_tree = draft.get('logic_tree')
        if not isinstance(atoms, list) or not atoms:
            raise ValueError('The draft must contain at least one atomic constraint.')
        if not isinstance(logic_tree, (dict, str)):
            raise ValueError('The draft logic tree is invalid.')
        atom_map = {}
        for item in atoms:
            if not isinstance(item, dict) or not item.get('id') or not item.get('normalized_constraint'):
                raise ValueError('Each atomic constraint requires an ID and normalized constraint.')
            atom_map[str(item['id'])] = item
        referenced = cls._logic_references(logic_tree)
        unknown = referenced - set(atom_map)
        if unknown:
            raise ValueError(f"Logic references unknown atomic IDs: {', '.join(sorted(unknown))}.")

        applicability = cls._rehydrate_binding(
            draft.get('applicability_binding'), role='applicability', irr=irr,
        )
        supplied = {
            str(item.get('atomic_constraint_id')): item
            for item in (draft.get('constraint_bindings') or [])
            if isinstance(item, dict)
        }
        bindings = []
        for atom in atoms:
            binding = supplied.get(str(atom['id']))
            if not binding:
                raise ValueError(f"{atom['id']} has no execution binding.")
            bindings.append(cls._rehydrate_binding(
                binding, role='constraint', atom=atom, irr=irr,
            ))

        atoms, logic_tree, bindings, structure_corrections = reconcile_compilation_structure(
            atoms,
            logic_tree,
            bindings,
        )
        logic_tree, logic_corrections = reconcile_logic_with_bindings(
            logic_tree,
            bindings,
        )

        generated_code = compile_rule(logic_tree, applicability, bindings)
        validation = validate_generated_code(generated_code)
        public_applicability = {k: v for k, v in applicability.items() if k != 'runtime'}
        public_constraints = [{k: v for k, v in item.items() if k != 'runtime'} for item in bindings]
        execution_bindings = [
            {**public_applicability, 'atomic_constraint_id': 'Applicability', 'role': 'applicability'},
            *({**item, 'role': 'condition'} for item in public_constraints),
        ]
        tools = sorted({item['audit_function'] for item in [applicability, *bindings]} | {'get_val', 'submit_result'})
        return AgentAGenerationResult(
            rule_text=irr['constraint_condition'],
            system_prompt={'style': 'human_corrected_draft'},
            tool_schema=tools,
            generated_code=generated_code,
            validation=validation,
            rule_snapshot={
                'runtime_mode': 'human_corrected_draft',
                'runtime_label': 'Human-corrected draft compiled deterministically',
                'logic_corrections': [*structure_corrections, *logic_corrections],
            },
            irr=irr,
            atomic_constraints=atoms,
            logic_tree=logic_tree,
            logical_expression=render_logic_expression(logic_tree),
            applicability_binding=public_applicability,
            constraint_bindings=public_constraints,
            execution_bindings=execution_bindings,
            binding_source='human_corrected',
            binding_validation={'valid': True, 'errors': []},
            raw_output=None,
            finish_reason='human_corrected',
        )

    @staticmethod
    def _logic_references(node: Any) -> set[str]:
        if isinstance(node, str):
            return {node}
        if not isinstance(node, dict):
            return set()
        return {
            item for values in node.values() if isinstance(values, list)
            for value in values for item in AgentAService._logic_references(value)
        }

    @staticmethod
    def _rehydrate_binding(raw: Any, *, role: str, irr: dict[str, str], atom=None):
        if not isinstance(raw, dict):
            raise ValueError(f'{role.title()} binding is invalid.')
        capability_id = str(raw.get('capability_id') or '')
        capability = CAPABILITY_CATALOG.get(capability_id)
        if not capability or role not in capability.get('roles', []):
            raise ValueError(f'{role.title()} binding has an unsupported audit capability.')
        requested_source = raw.get('data_source') or capability['data_source']
        requested_field = raw.get('field') or capability['field']
        if (requested_source, requested_field) != (capability['data_source'], capability['field']):
            compatible = next((
                (candidate_id, candidate) for candidate_id, candidate in CAPABILITY_CATALOG.items()
                if role in candidate.get('roles', [])
                and candidate['data_source'] == requested_source
                and candidate['field'] == requested_field
                and candidate['function'] == capability['function']
            ), None)
            if not compatible:
                raise ValueError(
                    f"{role.title()} binding: {requested_source} / {requested_field} is incompatible with {capability['function']}()."
                )
            capability_id, capability = compatible
        parameters = raw.get('function_parameters') or {}
        return materialize_binding(
            capability_id, parameters, role=role, atom=atom,
            object_text=irr['constraint_object'],
            compilation_strategy=raw.get('compilation_strategy') or 'human_corrected',
        )

    @staticmethod
    def _normalize_irr(irr: dict[str, str] | None, rule_text: str) -> dict[str, str]:
        if irr:
            normalized = {
                'rule_category': str(irr.get('rule_category') or '').strip(),
                'constraint_object': str(irr.get('constraint_object') or '').strip(),
                'constraint_condition': str(irr.get('constraint_condition') or '').strip(),
            }
        else:
            normalized = {
                'rule_category': '',
                'constraint_object': '',
                'constraint_condition': (rule_text or '').strip(),
            }
        if not normalized['constraint_condition']:
            raise ValueError('Constraint Condition is required.')
        return normalized

    @staticmethod
    def validate_code(rule_code: str) -> dict[str, Any]:
        try:
            tree = ast.parse(rule_code)
        except SyntaxError as exc:
            return {'valid': False, 'errors': [str(exc)]}

        errors: list[str] = []
        execute = next(
            (node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'execute_rule'),
            None,
        )
        if execute is None or len(execute.args.args) != 1 or execute.args.args[0].arg != 'ctx':
            errors.append('missing execute_rule(ctx) entrypoint')
        if any(isinstance(node, (ast.Import, ast.ImportFrom)) for node in ast.walk(tree)):
            errors.append('imports are not allowed')

        calls = {
            node.func.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        unknown = sorted(calls - APPROVED_AUDIT_FUNCTIONS - SAFE_BUILTINS)
        if unknown:
            errors.append(f"unapproved function calls: {', '.join(unknown)}")
        has_submit_return = bool(execute) and any(
            isinstance(node, ast.Return)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and node.value.func.id == 'submit_result'
            for node in ast.walk(execute)
        )
        if execute and not has_submit_return:
            errors.append('missing return submit_result(...)')
        return {'valid': not errors, 'errors': errors}
