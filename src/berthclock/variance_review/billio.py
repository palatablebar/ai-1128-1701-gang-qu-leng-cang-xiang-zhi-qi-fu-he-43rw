import csv
import io
from hashlib import sha256
from math import isfinite
from pathlib import Path
from unicodedata import normalize

from ..reefer_tickets.csvio import instant
from .contracts import BillIntake, DemurrageBill, QuarantinedBill

BILL_FIELDS = (
    'container_ticket', 'manifest_edition', 'bill_issued_at', 'bill_received_at',
    'billed_hours', 'billed_amount', 'hourly_rate',
)


def _number(raw: str) -> float:
    value = float(normalize('NFKC', raw.strip()))
    if not isfinite(value):
        raise ValueError('nonfinite_bill_value')
    return value


def _unsigned(raw: str) -> int:
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ValueError('invalid_revision') from exc
    if not 1 <= value <= 999:
        raise ValueError('invalid_revision')
    return value


def parse_demurrage_bill(row: dict[str, str]) -> DemurrageBill:
    key = row['container_ticket'].strip()
    if not key or len(key) > 48 or any(c in key for c in '\r\n\t'):
        raise ValueError('invalid_ticket_key')
    issued, received = instant(row['bill_issued_at']), instant(row['bill_received_at'])
    billed_hours = _number(row['billed_hours'])
    billed_amount = _number(row['billed_amount'])
    hourly_rate = _number(row['hourly_rate'])
    if billed_hours < 0 or billed_amount < 0 or hourly_rate <= 0:
        raise ValueError('invalid_bill_amount')
    return DemurrageBill(key, _unsigned(row['manifest_edition']), issued, received, billed_hours, billed_amount, hourly_rate)


def import_demurrage_bills(text: str, freeze_at=None) -> BillIntake:
    """解析账单文本。

    只做格式校验、重复传输合并与同班冲突拒收；当提供 ``freeze_at`` 时，冻结窗之后
    才可用的账单先分流为迟到样本，不参与冲突判定，也不进入本次训练与回验。
    """
    reader = csv.DictReader(io.StringIO(text.lstrip('﻿')), strict=True)
    if not reader.fieldnames or tuple(reader.fieldnames) != BILL_FIELDS:
        raise ValueError('invalid_bill_header')
    accepted: dict[tuple[str, int], DemurrageBill] = {}
    banned: set[tuple[str, int]] = set()
    rejected: list[QuarantinedBill] = []
    quarantined: list[QuarantinedBill] = []
    retries = 0
    for row in reader:
        line = reader.line_num
        key = (row.get('container_ticket') or '').strip()
        try:
            edition = int((row.get('manifest_edition') or '').strip())
        except ValueError:
            edition = -1
        received_text = (row.get('bill_received_at') or '').strip()
        if any(value is None for value in row.values()):
            rejected.append(QuarantinedBill(key, edition, received_text, 'invalid_columns', f'line {line}'))
            continue
        try:
            bill = parse_demurrage_bill(row)
        except ValueError as exc:
            rejected.append(QuarantinedBill(key, edition, received_text, str(exc), f'line {line}'))
            continue
        if freeze_at is not None and bill.bill_received_at > freeze_at:
            quarantined.append(QuarantinedBill(
                bill.key, bill.manifest_edition, bill.bill_received_at.isoformat(),
                'late_bill', f'账单在冻结窗 {freeze_at.isoformat()} 之后到达，留待下一班'))
            continue
        identity = bill.identity
        if identity in banned:
            rejected.append(QuarantinedBill(key, edition, received_text, 'conflicting_bill', f'line {line}'))
            continue
        previous = accepted.get(identity)
        if previous is None:
            accepted[identity] = bill
        elif previous == bill:
            retries += 1
        else:
            accepted.pop(identity)
            banned.add(identity)
            rejected.append(QuarantinedBill(key, edition, received_text, 'conflicting_bill',
                                            f'line {line}: 同单号同修订账单取值冲突'))
    bills = tuple(bill for identity, bill in sorted(accepted.items()) if identity not in banned)
    late = tuple(sorted(quarantined, key=lambda item: (item.key, item.manifest_edition)))
    return BillIntake(bills, late, tuple(sorted(rejected, key=lambda item: (item.key, item.manifest_edition))), retries)


def load_demurrage_bill_packet(directory: Path, freeze_at=None):
    path = directory / 'demurrage_bills.csv'
    text = path.read_text(encoding='utf-8')
    intake = import_demurrage_bills(text, freeze_at)
    source_sha = sha256(text.encode('utf-8')).hexdigest()
    return intake, path.name, source_sha
