import json
from datetime import datetime, timezone

from ..berth_ledger.contracts import PublishError, StalePlan
from ..berth_ledger.export import canonical, digest
from .storage import VarianceRegister, variance_version

HEAD = 'version, document, issued_at, operator, item_count, reduction_hours, reduction_amount, bill_source_sha256'


def variance_register_version(register: VarianceRegister):
    with register.connection() as database:
        return variance_version(database)


def variance_register_history(register: VarianceRegister, limit=30):
    if not 1 <= limit <= 100:
        raise PublishError('invalid_history_window')
    with register.connection() as database:
        rows = database.execute(f'SELECT {HEAD} FROM variance_releases ORDER BY version DESC LIMIT ?', (limit,)).fetchall()
    return [dict(row) for row in rows]


def read_variance_release(register: VarianceRegister, requested):
    with register.connection() as database:
        row = database.execute(f'SELECT {HEAD}, body FROM variance_releases WHERE version = ?', (requested,)).fetchone()
    if row is None:
        return None
    metadata = dict(row)
    body = json.loads(metadata.pop('body'))
    return {'release': metadata, 'worksheet': body}


def sign_variance_worksheet(register: VarianceRegister, worksheet: dict, claimed_digest, expected_version, operator):
    operator = operator.strip()
    if not operator or len(operator) > 40 or not operator.isprintable():
        raise PublishError('invalid_operator')
    fingerprint = digest(worksheet)
    if claimed_digest != fingerprint:
        raise StalePlan('worksheet_changed')
    lines = worksheet['lines']
    if not lines:
        raise PublishError('nothing_to_publish')
    totals = worksheet['totals']
    with register.transaction() as database:
        existing = database.execute('SELECT version FROM variance_releases WHERE document = ?', (fingerprint,)).fetchone()
        if existing:
            return {'version': existing['version'], 'document': fingerprint, 'replay': True}
        latest = variance_version(database)
        if latest != expected_version:
            raise StalePlan('register_changed')
        entry = {
            'version': latest + 1, 'document': fingerprint,
            'issued_at': datetime.now(timezone.utc).isoformat(), 'operator': operator,
            'item_count': len(lines), 'reduction_hours': totals['reduction_hours'],
            'reduction_amount': totals['reduction_amount'],
            'bill_source_sha256': worksheet['bill_source_sha256'],
        }
        database.execute(
            f'INSERT INTO variance_releases ({HEAD}, body) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (entry['version'], entry['document'], entry['issued_at'], entry['operator'], entry['item_count'],
             entry['reduction_hours'], entry['reduction_amount'], entry['bill_source_sha256'], canonical(worksheet)),
        )
    return {**entry, 'replay': False}
