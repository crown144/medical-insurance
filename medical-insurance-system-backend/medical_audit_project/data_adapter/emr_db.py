"""Read exported Hainan EMR documents and visit data from the same MySQL source."""

import json
import re
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from django.conf import settings
from pymysql.err import MySQLError
from sqlalchemy import bindparam, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.pool import NullPool


class HainanEmrError(Exception):
    """A Hainan EMR error safe to show in task and API status."""


class HainanEmrUnavailableError(HainanEmrError):
    pass


class AmbiguousEmrRecordError(HainanEmrError):
    pass


class InvalidEmrRecordError(HainanEmrError):
    pass


def get_hainan_emr_url():
    raw_url = (getattr(settings, 'HAINAN_EMR_DATABASE_URL', '') or '').strip()
    if not raw_url:
        try:
            raw_url = (Path(settings.BASE_DIR) / '.env.hainan-emr-url').read_text(encoding='utf-8').strip()
        except FileNotFoundError:
            pass
        except (OSError, UnicodeError):
            raise HainanEmrUnavailableError('无法读取海南三医病历数据库连接配置。') from None
    if not raw_url:
        raise HainanEmrUnavailableError('海南三医病历数据库未配置。')
    if '\n' in raw_url or '\r' in raw_url:
        raise HainanEmrUnavailableError('海南三医病历数据库连接配置必须为单行。')
    try:
        url = make_url(raw_url)
    except (ArgumentError, ValueError):
        raise HainanEmrUnavailableError('海南三医病历数据库连接配置无效。') from None
    if url.drivername != 'mysql+pymysql' or not (url.host and url.username and url.database):
        raise HainanEmrUnavailableError('海南三医病历数据库连接配置无效。')
    return url


@contextmanager
def _emr_connection(*, read_timeout=10):
    engine = create_engine(
        get_hainan_emr_url(), poolclass=NullPool,
        connect_args={'connect_timeout': 5, 'read_timeout': read_timeout, 'write_timeout': 10},
        hide_parameters=True,
    )
    try:
        with engine.connect() as connection:
            yield connection
    finally:
        engine.dispose()


@contextmanager
def hainan_emr_cursor():
    """Use PyMySQL parameters for the same batched visit query as the legacy source."""
    with _emr_connection(read_timeout=125) as connection, connection.connection.cursor() as cursor:
        yield cursor


def _select_rows(query, parameters):
    try:
        with _emr_connection() as connection:
            return connection.execute(text(query), parameters).fetchall()
    except (SQLAlchemyError, OSError):
        raise HainanEmrUnavailableError('无法读取海南三医病历数据库。') from None


def get_hainan_emr_record(
    mdc_org_cd: str,
    inhos_no: str,
    *,
    dss_nm: str | None = None,
) -> dict[str, Any] | None:
    """Return one exported JSON object, or None when the visit has no match."""
    if not mdc_org_cd.strip() or not inhos_no.strip():
        raise HainanEmrError('医院编码和住院号不能为空。')

    query = (
        'SELECT json_content FROM record_store_medicalrecordexport '
        'WHERE mdc_org_cd = :mdc_org_cd AND inhos_no = :inhos_no'
    )
    parameters = {'mdc_org_cd': mdc_org_cd, 'inhos_no': inhos_no}
    if dss_nm is not None:
        query += ' AND dss_nm = :dss_nm'
        parameters['dss_nm'] = dss_nm
    rows = _select_rows(query + ' LIMIT 2', parameters)

    if not rows:
        return None
    if len(rows) > 1:
        raise AmbiguousEmrRecordError('同一机构和住院号匹配多个病种，请在任务中指定病种名称。')

    record = rows[0][0]
    if not isinstance(record, dict):
        try:
            record = json.loads(record)
        except (TypeError, json.JSONDecodeError, UnicodeDecodeError):
            raise InvalidEmrRecordError('海南三医病历的 json_content 不是有效的 JSON 对象。') from None
    if not isinstance(record, dict):
        raise InvalidEmrRecordError('海南三医病历的 json_content 不是有效的 JSON 对象。')
    return record


def search_hainan_emr_visits(
    mdc_org_cd: str,
    *,
    limit: int,
    dss_nm: str = '',
    start: datetime | None = None,
    end: datetime | None = None,
) -> tuple[list[str], bool]:
    conditions = ['mdc_org_cd = :mdc_org_cd']
    parameters = {'mdc_org_cd': mdc_org_cd, 'limit': limit + 1}
    if dss_nm:
        conditions.append('dss_nm = :dss_nm')
        parameters['dss_nm'] = dss_nm
    if start is not None:
        conditions.append('dscg_tm >= :start')
        parameters['start'] = start
    if end is not None:
        conditions.append('dscg_tm < :end')
        parameters['end'] = end

    rows = _select_rows(
        'SELECT DISTINCT inhos_no FROM record_store_medicalrecordexport '
        f"WHERE {' AND '.join(conditions)} ORDER BY inhos_no LIMIT :limit",
        parameters,
    )
    return [row[0] for row in rows[:limit]], len(rows) > limit


# Keep the two identifier namespaces separate. These are the structured paths
# consumed by the Hainan admission adapter, not columns assumed to exist in MySQL.
_HISTORY_SECTIONS = ('基本信息', '病案首页', '就诊信息', '住院信息', '医保信息', '患者信息')
_PATIENT_KEYS = ('患者ID', '患者Id', '患者id', '患者编号')
_CERTIFICATE_KEYS = (
    'certno', 'cert_no', 'CERTNO', 'CERT_NO',
    '证件号码', '证件号', '身份证号', '身份证号码', '患者证件号码', '患者身份证号',
)


def _identity_projection(keys):
    # One multi-path JSON_EXTRACT per identifier type. MySQL wraps all matches
    # in a JSON array and omits absent paths. Only hard-coded keys enter SQL.
    prefixes = ['$']
    for section in _HISTORY_SECTIONS:
        prefixes.extend((f'$."{section}"', f'$."{section}"[*]'))
    paths = ', '.join(f"""'{prefix}."{key}"'""" for prefix in prefixes for key in keys)
    return f'CASE WHEN JSON_VALID(json_content) THEN JSON_EXTRACT(json_content, {paths}) END'


def _identity_key(value, *, certificate=False):
    if type(value) not in (str, int):
        return ''
    key = str(value).strip()
    return key.upper() if certificate and re.fullmatch(r'\d{17}x', key) else key


def _matches_identity(raw, wanted, *, certificate=False):
    if raw is None or not wanted:
        return False
    try:
        values = raw if isinstance(raw, list) else json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        values = None
    if not isinstance(values, list):
        raise HainanEmrUnavailableError('三医历史病历的身份字段格式异常，未完成回查。')
    return any(_identity_key(value, certificate=certificate) in wanted for value in values)


def iter_hainan_history(
    org: str, start: datetime | None, end: datetime, patient_ids: Iterable[str], certnos: Iterable[str],
    *, include_undated: bool = False, exclude_ids: Iterable[str] | None = None,
) -> Iterator[tuple[str, dict[str, Any] | None]]:
    """Stream same-facility history by identity without the UI's disease or row limits.

    The first pass retains just the matching admission keys. Finish its server-side
    cursor before loading the matching exports on the same read connection. Return
    every readable version for ambiguity checks. A key with no readable version
    is reported once as (key, None), never once per corrupt duplicate.
    """
    org = org.strip()
    if not org or end is None:
        raise HainanEmrError('回查三医历史病历需要机构代码和截止时间。')
    patients = {_identity_key(v) for v in patient_ids} - {''}
    certificates = {_identity_key(v, certificate=True) for v in certnos} - {''}
    excluded = {str(v).strip() for v in (exclude_ids or ())}
    if not patients and not certificates:
        return
    params = {'org': org, 'end': end}
    window = 'dscg_tm < :end'
    if start is not None:
        window = 'dscg_tm >= :start AND ' + window
        params['start'] = start
    if include_undated:
        window = f'({window}) OR dscg_tm IS NULL'
    scope = f'FROM record_store_medicalrecordexport WHERE mdc_org_cd = :org AND ({window})'
    patient_sql = _identity_projection(_PATIENT_KEYS) if patients else 'NULL'
    cert_sql = _identity_projection(_CERTIFICATE_KEYS) if certificates else 'NULL'
    scan = text(f'SELECT mdc_org_cd, inhos_no, {patient_sql}, {cert_sql} {scope}')
    details = text(
        f'SELECT mdc_org_cd, inhos_no, json_content {scope} AND inhos_no IN :numbers'
    ).bindparams(bindparam('numbers', expanding=True))
    try:
        with _emr_connection(read_timeout=125) as connection:
            stream = connection.execution_options(stream_results=True, max_row_buffer=256)
            matched = {}
            with stream.execute(scan, params) as result:
                for facility, number, ids, certs in result:
                    key = str(number).strip() if number is not None else ''
                    if str(facility).strip() != org or not key or key in excluded:
                        continue
                    if _matches_identity(ids, patients) or _matches_identity(certs, certificates, certificate=True):
                        matched[key] = None
            keys = list(matched)
            for offset in range(0, len(keys), 100):
                batch = keys[offset:offset + 100]
                outstanding = set(batch)
                with stream.execute(details, {**params, 'numbers': batch}) as result:
                    for facility, number, raw in result.yield_per(1):
                        key = str(number).strip()
                        if str(facility).strip() != org or key not in batch:
                            continue
                        try:
                            record = raw if isinstance(raw, dict) else json.loads(raw)
                        except (TypeError, ValueError, RecursionError):
                            continue
                        if isinstance(record, dict) and record and not record.get('error'):
                            outstanding.discard(key)
                            yield key, record
                for key in outstanding:
                    yield key, None
    except HainanEmrError:
        raise
    except (SQLAlchemyError, MySQLError, OSError, ValueError) as exc:
        # Do not leak driver parameters or fall back to pulling every patient's
        # document when the database lacks the required JSON functions.
        args = getattr(getattr(exc, 'orig', exc), 'args', ())
        if args and args[0] in (1064, 1235, 1305, 3143):
            raise HainanEmrUnavailableError('三医病历库不支持所需的 JSON 查询，历史病历未核实。') from None
        raise HainanEmrUnavailableError('无法回查三医历史病历，请核对连接、查询权限和超时设置。') from None
