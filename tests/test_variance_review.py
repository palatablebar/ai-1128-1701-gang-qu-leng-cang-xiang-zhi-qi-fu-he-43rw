import csv
import io
from dataclasses import replace
from pathlib import Path

import pytest

from berthclock.berth_ledger.export import digest
from berthclock.settings import DECISION_HOLD, DECISION_REDUCE, DECISION_SUPPLEMENT, VARIANCE_MATERIAL_HOURS
from berthclock.variance_review.billio import import_demurrage_bills
from berthclock.variance_review.export import export_variance_worksheet_csv
from berthclock.variance_review.register import (
    read_variance_release, sign_variance_worksheet, variance_register_history, variance_register_version,
)
from berthclock.variance_review.service import build_variance_worksheet, load_demurrage_bills
from berthclock.variance_review.storage import VarianceRegister
from berthclock.workflow import DisputeDocketDesk


@pytest.fixture(scope='session')
def variance_desk():
    return DisputeDocketDesk()


@pytest.fixture(scope='session')
def worksheet(variance_desk):
    intake, source_file, source_sha = variance_desk.variance_bill_intake()
    return build_variance_worksheet(variance_desk, intake, source_file, source_sha).serialize()


def _line(worksheet, key):
    return next(line for line in worksheet['lines'] if line['key'] == key)


def test_late_bills_are_quarantined_and_never_enter_the_worksheet(variance_desk, worksheet):
    # 晚到回执样本留在下一班，不混入本次训练与回验
    quarantine = {(item['key'], item['reason']) for item in worksheet['quarantined']}
    assert ('1701-0625', 'late_bill') in quarantine
    assert ('1701-0627', 'late_bill') in quarantine
    assert ('1701-0901', 'no_visible_ticket') in quarantine
    keys = {line['key'] for line in worksheet['lines']}
    # 迟到账单不覆盖在岗票的本班账单值
    assert _line(worksheet, '1701-0625')['billed_hours'] == 71.0
    assert _line(worksheet, '1701-0627')['billed_hours'] == 47.0
    # 全部 19 张当前票逐票落版
    assert len(keys) == 19
    assert worksheet['backcheck_usable'] is True


def test_historical_late_receipt_stays_out_of_training_and_backcheck(variance_desk):
    # 历史侧的迟到回执（1701-0575，回执在回验截止后才到）同样被排除
    population = variance_desk.reefer_ticket_population
    holdout_keys = {pair.reefer_ticket.key for pair in population.double_sign_review_holdout}
    training_keys = {pair.reefer_ticket.key for pair in population.berth_assessment_training}
    assert '1701-0575' not in holdout_keys
    assert '1701-0575' not in training_keys
    assert population.excluded['late_receipt'] >= 1


def test_malformed_bill_is_rejected_not_silently_dropped(variance_desk):
    intake = variance_desk.variance_bill_intake()[0]
    assert any(item.key == '1701-0615' and item.reason == 'nonfinite_bill_value' for item in intake.rejected)
    # 重复传输合并为重试计数
    assert intake.retries == 1


def test_strong_evidence_overbilled_ticket_uses_conservative_band_not_point(worksheet):
    line = _line(worksheet, '1701-0607')
    assert line['decision'] == DECISION_REDUCE
    assert line['evidence_grade'] == 'strong'
    # 核减小时 = 账单 − 保守上沿，而不是账单 − 点估计
    assert line['reduction_hours'] == pytest.approx(line['billed_hours'] - line['upper_hours'])
    assert line['reduction_hours'] < line['billed_hours'] - line['point_estimate']
    assert line['reduction_amount'] == pytest.approx(line['reduction_hours'] * line['hourly_rate'], abs=0.01)
    assert line['reduction_hours'] > VARIANCE_MATERIAL_HOURS


def test_reduction_hours_and_evidence_basis_land_in_the_same_immutable_line(worksheet):
    for line in worksheet['lines']:
        if line['decision'] == DECISION_REDUCE:
            assert line['reduction_hours'] > 0 and line['reduction_amount'] > 0
            assert line['evidence_basis'] and any('保守上沿' in item for item in line['evidence_basis'])
        else:
            assert line['reduction_hours'] == 0 and line['reduction_amount'] == 0


def test_weak_evidence_never_reduces_on_point_estimate_and_queues_supplement(worksheet):
    # 0613 两路读数缺失、0614 未知分类：即便账单高估也只能补证，不能按点值核减
    for key in ('1701-0613', '1701-0614'):
        line = _line(worksheet, key)
        assert line['decision'] == DECISION_SUPPLEMENT
        assert line['decision_reason'] == 'evidence_insufficient'
        assert line['evidence_grade'] == 'weak'
        assert line['reduction_hours'] == 0 and line['reduction_amount'] == 0
        assert line['supplement_priority'] is not None
        assert any('不得按点估计直接核减' in item or '需补' in item for item in line['evidence_basis'])


def test_supplement_priority_orders_by_money_deadline_and_support(worksheet):
    queued = [line for line in worksheet['lines'] if line['decision'] == DECISION_SUPPLEMENT]
    priorities = [line['supplement_priority'] for line in queued]
    # 底稿内补证行已按系统裁决优先级降序稳定排列
    assert priorities == sorted(priorities, reverse=True)
    # 影响金额最大、截止余量最紧的 0614 排在最前
    assert queued[0]['key'] == '1701-0614'


def test_protected_tickets_hold_even_when_overbilled_and_evidence_is_strong(worksheet):
    # 0610 海关签位缺失但读数与回验充分：保护动作维持，证据等级仍记 strong
    line = _line(worksheet, '1701-0610')
    assert line['decision'] == DECISION_HOLD
    assert line['decision_reason'] == 'customs_clearance_missing'
    assert line['evidence_grade'] == 'strong'
    assert line['reduction_hours'] == 0
    # 申诉冻结箱票禁止核减
    assert _line(worksheet, '1701-0609')['decision_reason'] == 'appeal_freeze_protected'
    assert _line(worksheet, '1701-0621')['decision_reason'] == 'appeal_freeze_protected'
    # 申诉截止已过，错过窗口也不得核减
    assert _line(worksheet, '1701-0617')['decision_reason'] == 'claim_window_closed'


def test_in_band_bills_are_maintained(worksheet):
    line = _line(worksheet, '1701-0611')
    assert line['decision'] == DECISION_HOLD
    assert line['decision_reason'] == 'variance_within_tolerance'


def test_same_frozen_window_recomputes_to_identical_version(variance_desk):
    first = DisputeDocketDesk().variance_worksheet()
    second = DisputeDocketDesk().variance_worksheet()
    assert digest(first) == digest(second)
    assert [(line['key'], line['decision'], line['reduction_hours']) for line in first['lines']] == \
           [(line['key'], line['decision'], line['reduction_hours']) for line in second['lines']]


def test_worksheet_totals_reconcile_with_lines(worksheet):
    totals = worksheet['totals']
    assert sum(totals['decisions'].values()) == totals['tickets'] == len(worksheet['lines'])
    assert totals['reduction_hours'] == pytest.approx(sum(line['reduction_hours'] for line in worksheet['lines']))
    assert totals['reduction_amount'] == pytest.approx(sum(line['reduction_amount'] for line in worksheet['lines']))
    assert totals['billed_amount_total'] == pytest.approx(sum(line['billed_amount'] for line in worksheet['lines']))


def test_worksheet_records_bill_source_hash_for_traceability(variance_desk, worksheet):
    source = Path(variance_desk._records_path) / 'demurrage_bills.csv'
    import hashlib
    assert worksheet['bill_source_sha256'] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert worksheet['bill_source_file'] == 'demurrage_bills.csv'


def test_sign_register_replay_stale_and_immutable_readback(variance_desk, worksheet, tmp_path):
    register = VarianceRegister(tmp_path / 'variance.sqlite3')
    fingerprint = digest(worksheet)
    issued = sign_variance_worksheet(register, worksheet, fingerprint, 0, '差异复核签发员')
    assert issued['version'] == 1 and issued['replay'] is False
    # 同稿重发回到同一版本
    replay = sign_variance_worksheet(register, worksheet, fingerprint, 0, '重复提交')
    assert replay['version'] == 1 and replay['replay'] is True
    # 旧台账版本请求新稿触发 409 语义
    from berthclock.berth_ledger.contracts import StalePlan
    changed = {**worksheet, 'rate_per_hour': worksheet['rate_per_hour'] + 1}
    with pytest.raises(StalePlan, match='register_changed'):
        sign_variance_worksheet(register, changed, digest(changed), 0, '第二班')
    # 篡改稿无法通过摘要校验
    with pytest.raises(StalePlan, match='worksheet_changed'):
        sign_variance_worksheet(register, changed, fingerprint, 1, '篡改稿')
    stored = read_variance_release(register, 1)
    assert digest(stored['worksheet']) == fingerprint
    assert stored['release']['bill_source_sha256'] == worksheet['bill_source_sha256']
    assert variance_register_version(register) == 1
    assert variance_register_history(register)[0]['document'] == fingerprint


def test_csv_export_keeps_every_decision_and_quarantine_row(worksheet):
    output = export_variance_worksheet_csv(worksheet)
    rows = list(csv.DictReader(io.StringIO(output.lstrip('﻿'))))
    decision_rows = [row for row in rows if row['结论'] in (DECISION_REDUCE, DECISION_HOLD, DECISION_SUPPLEMENT)]
    assert len(decision_rows) == len(worksheet['lines'])
    quarantined = [row for row in rows if row['结论'] == '隔离-下一班']
    assert len(quarantined) == len(worksheet['quarantined'])
    sample = next(row for row in decision_rows if row['结论'] == DECISION_REDUCE)
    assert float(sample['核减小时']) > 0 and sample['证据依据']


def test_wide_band_blocks_point_reduction_even_with_clean_readings(variance_desk):
    # 人为放宽宽带门槛：证据不再充分，强票应转为补证而非点值核减
    from berthclock.variance_review import service as module
    original = module.VARIANCE_WIDE_BAND_HOURS
    module.VARIANCE_WIDE_BAND_HOURS = 0.0
    try:
        intake, source_file, source_sha = variance_desk.variance_bill_intake()
        widened = build_variance_worksheet(variance_desk, intake, source_file, source_sha).serialize()
    finally:
        module.VARIANCE_WIDE_BAND_HOURS = original
    line = _line(widened, '1701-0607')
    assert line['decision'] == DECISION_SUPPLEMENT
    assert line['reduction_hours'] == 0
    assert any('误差带过宽' in item for item in line['evidence_basis'])


def test_unusable_backcheck_routes_overbilled_ticket_to_supplement(variance_desk):
    from berthclock.demurrage_replay.contracts import DoubleSignReviewReport
    report = variance_desk.double_sign_review_report
    weak_report = replace(report, usable=False, reason='holdout_too_small')
    desk = variance_desk
    original = desk.double_sign_review_report
    desk.double_sign_review_report = weak_report
    try:
        intake, source_file, source_sha = desk.variance_bill_intake()
        blocked = build_variance_worksheet(desk, intake, source_file, source_sha).serialize()
    finally:
        desk.double_sign_review_report = original
    # 回验支持不足时，没有任何票可以按点估计直接核减
    assert all(line['decision'] != DECISION_REDUCE for line in blocked['lines'])
    line = _line(blocked, '1701-0607')
    assert line['decision'] == DECISION_SUPPLEMENT
    assert any('回验支持不足' in item for item in line['evidence_basis'])


def test_bill_parser_rejects_bad_header_and_conflicts(tmp_path):
    with pytest.raises(ValueError, match='invalid_bill_header'):
        import_demurrage_bills('wrong,header\n1,2\n')
    text = '\n'.join((
        'container_ticket,manifest_edition,bill_issued_at,bill_received_at,billed_hours,billed_amount,hourly_rate',
        'X-1,1,2026-10-15T09:00:00+00:00,2026-10-15T09:30:00+00:00,50,900,18',
        'X-1,1,2026-10-15T09:00:00+00:00,2026-10-15T09:31:00+00:00,55,990,18',
    ))
    intake = import_demurrage_bills(text)
    assert not intake.bills
    assert any(item.reason == 'conflicting_bill' for item in intake.rejected)
