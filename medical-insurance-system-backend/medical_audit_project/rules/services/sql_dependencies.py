"""Identify table and column references without running a saved SQL rule."""

from collections import defaultdict

import sqlparse
from sqlparse import sql, tokens
from sqlparse.exceptions import SQLParseError


def _significant(group):
    return [
        token for token in group.tokens
        if not token.is_whitespace and not isinstance(token, sql.Comment)
        and token.ttype not in tokens.Comment
    ]


def _identifiers(token):
    if isinstance(token, sql.IdentifierList):
        return token.get_identifiers()
    return (token,)


def _query_scopes(group):
    if any(token.ttype is tokens.DML and token.normalized == 'SELECT' for token in group.tokens):
        yield group
    for token in group.get_sublists():
        yield from _query_scopes(token)


def _select_sequences(scope):
    sequence = []
    for token in _significant(scope):
        if token.ttype in tokens.Keyword and token.normalized.split()[0] in {'UNION', 'INTERSECT', 'EXCEPT'}:
            yield sequence
            sequence = []
        else:
            sequence.append(token)
    yield sequence


def _cte_names(group):
    sequence = _significant(group)
    for index, token in enumerate(sequence[:-1]):
        if token.ttype is tokens.Keyword.CTE and token.normalized == 'WITH':
            ctes = sequence[index + 1]
            if ctes.normalized == 'RECURSIVE' and index + 2 < len(sequence):
                ctes = sequence[index + 2]
            return {item.get_name().casefold() for item in _identifiers(ctes)
                    if isinstance(item, sql.Identifier) and item.get_name()}
    return set()


def _select_relations(sequence, cte_names):
    aliases, relation_positions = {}, set()
    for index, token in enumerate(sequence[:-1]):
        if token.ttype not in tokens.Keyword or not (
            token.normalized == 'FROM' or token.normalized.endswith('JOIN')
        ):
            continue
        relation_positions.add(index + 1)
        for relation in _identifiers(sequence[index + 1]):
            if isinstance(relation, sql.Identifier):
                name = relation.get_real_name()
                alias = relation.get_alias() or name
                parent = relation.get_parent_name()
                derived = any(isinstance(child, (sql.Parenthesis, sql.Function)) for child in relation.tokens)
            elif relation.ttype in tokens.Name:
                name = alias = relation.value
                parent = None
                derived = False
            else:
                continue
            if name and alias:
                table = '.'.join(part for part in (parent, name) if part)
                aliases[alias.casefold()] = None if derived or name.casefold() in cte_names else table
    return aliases, relation_positions


def _columns(token):
    if isinstance(token, sql.Parenthesis) and any(
        part.ttype is tokens.DML and part.normalized == 'SELECT' for part in token.tokens
    ):
        return
    if isinstance(token, sql.Function):
        for part in token.tokens[1:]:
            yield from _columns(part)
        return
    if isinstance(token, sql.Identifier):
        parts = _significant(token)
        if parts and parts[-1].value.strip('`"') == token.get_alias():
            parts.pop()
        if parts and parts[-1].normalized == 'AS':
            parts.pop()
        if parts and all(part.ttype in tokens.Name or part.ttype in tokens.String.Symbol
                         or part.ttype is tokens.Wildcard or part.value == '.' for part in parts):
            qualified = [part.value.strip('`"') for part in parts if part.value != '.']
            if qualified:
                yield ('.'.join(qualified[:-1]), qualified[-1])
            return
        for part in parts:
            yield from _columns(part)
        return
    if isinstance(token, sql.TokenList):
        for part in token.tokens:
            yield from _columns(part)
    elif token.ttype in tokens.Name or token.ttype is tokens.Wildcard:
        yield ('', token.value.strip('`"'))


def _inspect_select(sequence, cte_names, tables, unresolved):
    select_index = next((i for i, token in enumerate(sequence)
                         if token.ttype is tokens.DML and token.normalized == 'SELECT'), None)
    if select_index is None:
        return
    aliases, relation_positions = _select_relations(sequence, cte_names)
    if not aliases:
        return
    direct_tables = {table for table in aliases.values() if table}
    for table in direct_tables:
        tables.setdefault(table, set())
    default_table = next(iter(direct_tables)) if len(aliases) == 1 and direct_tables else None

    select_aliases = set()
    clause = 'SELECT'
    for index, token in enumerate(sequence[select_index + 1:], select_index + 1):
        if index in relation_positions:
            continue
        if token.ttype in tokens.Keyword and token.normalized in {'FROM', 'GROUP BY', 'HAVING', 'ORDER BY'}:
            clause = token.normalized
        if clause == 'SELECT':
            select_aliases.update(
                item.get_alias().casefold() for item in _identifiers(token)
                if isinstance(item, sql.Identifier) and item.get_alias()
            )
        for alias, column in _columns(token):
            if not alias and clause in {'GROUP BY', 'HAVING', 'ORDER BY'} and column.casefold() in select_aliases:
                continue
            table = aliases.get(alias.casefold().split('.')[-1]) if alias else default_table
            if table:
                tables[table].add(column)
            elif column != '*':
                unresolved.add('.'.join(part for part in (alias, column) if part))


def inspect_sql_dependencies(content):
    tables = defaultdict(set)
    unresolved = set()
    notes = []
    try:
        for statement in sqlparse.parse(content):
            cte_names = _cte_names(statement)
            for scope in _query_scopes(statement):
                scope_ctes = cte_names | _cte_names(scope)
                for sequence in _select_sequences(scope):
                    _inspect_select(sequence, scope_ctes, tables, unresolved)
    except (SQLParseError, RecursionError):
        notes.append('无法完整解析 SQL，请回看原始定义。')
    if not tables:
        notes.append('未识别到直接引用的源表。')
    if unresolved:
        notes.append('部分列来自子查询、别名或多表范围，未推定其归属。')
    return {
        'dependencies': [
            {'table': table, 'columns': sorted(columns), 'data_source': 'legacy_ods', 'evidence': 'sql_static'}
            for table, columns in sorted(tables.items())
        ],
        'unresolved_columns': sorted(unresolved),
        'dependency_notes': notes,
    }
