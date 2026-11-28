from pathlib import Path

from ..delay_huber.contracts import BerthAssessment
from ..demurrage_replay.contracts import DoubleSignReview, DoubleSignReviewReport
from ..reefer_tickets.contracts import ReeferTicket
from ..settings import (
    DECISION_HOLD, DECISION_REDUCE, DECISION_SUPPLEMENT, MODEL_LABEL, TARGET_NAME,
    VARIANCE_MATERIAL_HOURS, VARIANCE_MIN_GROUP_SUPPORT, VARIANCE_WIDE_BAND_HOURS,
)
from .billio import load_demurrage_bill_packet
from .contracts import BillIntake, DemurrageBill, QuarantinedBill, VarianceReviewLine, VarianceWorksheet


def load_demurrage_bills(directory: Path, freeze_at):
    """装载账单，并把冻结窗之后才可用的迟到回执样本整体隔离到下一班。

    迟到样本在解析阶段即分流，不参与冲突判定，也不进入本次训练、回验与底稿。
    """
    return load_demurrage_bill_packet(directory, freeze_at)


def _evidence_profile(berth_assessment: BerthAssessment, report: DoubleSignReviewReport):
    evidence = berth_assessment.feature_evidence
    missing = evidence.missing
    extrapolated = evidence.berth_assessment_out_of_reference
    known = evidence.berth_assessment_known_group and evidence.berth_assessment_group_support >= VARIANCE_MIN_GROUP_SUPPORT
    readings_ok = not missing and not extrapolated
    band = report.overall.berth_assessment_error_width
    band_ok = band is not None and band <= VARIANCE_WIDE_BAND_HOURS
    # 证据充分性只取决于回验支持、分类支持、读数完整度与误差带，与申诉/签位等保护状态无关。
    sufficient = report.usable and known and readings_ok and band_ok
    return evidence, missing, extrapolated, known, sufficient, band, band_ok


def _supplement_priority(reefer_ticket: ReeferTicket, claim_hours_remaining: float, reduction_amount: float):
    # 系统按影响金额、截止余量和证据支持自行裁决补证顺序：金额大、截止紧者优先。
    urgency = 1.0 + 6.0 / (6.0 + max(0.0, claim_hours_remaining))
    return reefer_ticket.fee_weight * urgency * (1.0 + reduction_amount / 1000.0)


def review_single_bill(
    reefer_ticket: ReeferTicket,
    bill: DemurrageBill,
    berth_assessment: BerthAssessment,
    review: DoubleSignReview,
    report: DoubleSignReviewReport,
    freeze_at,
):
    evidence, missing, extrapolated, known, sufficient, band, band_ok = _evidence_profile(berth_assessment, report)
    claim_hours_remaining = (reefer_ticket.claim_deadline - freeze_at).total_seconds() / 3600.0
    billed, upper, lower, point = bill.billed_hours, review.upper, review.lower, review.chosen
    gross_reduction = max(0.0, billed - upper)
    reduction_amount = round(gross_reduction * bill.hourly_rate, 2)

    basis: list[str] = []
    if report.usable:
        basis.append(f'回验可用:{report.metric} 模型{report.overall.berth_assessment_error:.4f}<=基线{report.overall.berth_assessment_baseline_error:.4f}')
    else:
        basis.append(f'回验不可用:{report.reason}')
    basis.append(f'留出窗保守误差带={None if band is None else round(band, 4)}小时（宽带上限{VARIANCE_WIDE_BAND_HOURS}小时）')
    basis.append(f'分类支持={evidence.berth_assessment_group_support} 已知分类={evidence.berth_assessment_known_group}')
    if missing:
        basis.append('缺失读数:' + '/'.join(missing))
    if extrapolated:
        basis.append('超训练参考域:' + '/'.join(extrapolated))

    # 先算保护动作，再算证据动作；保护动作不改变证据等级的记录。
    protected_reason = None
    if reefer_ticket.appeal_freeze:
        protected_reason = 'appeal_freeze_protected'
        basis.append('申诉冻结箱票：冻结窗内禁止核减，按账单维持')
    elif not reefer_ticket.customs_check:
        protected_reason = 'customs_clearance_missing'
        basis.append('海关未放行签位缺失：不具备核减受理条件，按账单维持')
    elif claim_hours_remaining <= 0:
        protected_reason = 'claim_window_closed'
        basis.append('申诉截止已过：不再发起核减，按账单维持')

    material = gross_reduction > VARIANCE_MATERIAL_HOURS
    if not material:
        basis.append(f'账单 {billed:.4f}h 未高出保守上沿 {upper:.4f}h 或差异不足 {VARIANCE_MATERIAL_HOURS}h，维持')

    reduction_hours = 0.0
    if protected_reason is not None:
        decision, reason = DECISION_HOLD, protected_reason
    elif not material:
        decision, reason = DECISION_HOLD, 'variance_within_tolerance'
    elif sufficient:
        decision, reason, reduction_hours = DECISION_REDUCE, 'conservative_band_reduction', gross_reduction
        basis.append(f'证据充分且误差带达标：按保守上沿 {upper:.4f}h 核减，不按点值 {point:.4f}h 核减')
    else:
        decision, reason = DECISION_SUPPLEMENT, 'evidence_insufficient'
        if not report.usable:
            basis.append(f'回验支持不足({report.reason})：不得按点估计直接核减')
        if not band_ok:
            basis.append('误差带过宽或缺失：点估计不可直接作为核减依据')
        if not known:
            basis.append('分类未知或样本稀疏，需补分类与同组样本证据')
        if missing:
            basis.append('需补现场读数:' + '/'.join(missing))
        if extrapolated:
            basis.append('需补参考域外读数凭证:' + '/'.join(extrapolated))
        basis.append('补齐证据后于申诉截止前复核')

    supplement_priority = None
    if decision == DECISION_SUPPLEMENT:
        supplement_priority = _supplement_priority(reefer_ticket, claim_hours_remaining, reduction_amount)

    return VarianceReviewLine(
        key=reefer_ticket.key, manifest_edition=reefer_ticket.manifest_edition,
        area=reefer_ticket.berth_circuit, cohort=reefer_ticket.movement_class,
        impact=reefer_ticket.fee_weight, decision=decision, decision_reason=reason,
        billed_hours=billed, billed_amount=bill.billed_amount, hourly_rate=bill.hourly_rate,
        point_estimate=point, lower_hours=lower, upper_hours=upper,
        residual_band_hours=band if band is not None else 0.0,
        reduction_hours=reduction_hours,
        reduction_amount=reduction_amount if decision == DECISION_REDUCE else 0.0,
        evidence_grade='strong' if sufficient else 'weak', evidence_basis=tuple(basis),
        fallback=review.fallback, missing_inputs=missing, extrapolated_inputs=extrapolated,
        cohort_support=evidence.berth_assessment_group_support,
        backcheck_usable=report.usable, backcheck_metric=report.metric,
        model_loss=report.overall.berth_assessment_error,
        baseline_loss=report.overall.berth_assessment_baseline_error,
        claim_due_at=reefer_ticket.claim_deadline.isoformat(),
        claim_hours_remaining=claim_hours_remaining,
        appeal_freeze=reefer_ticket.appeal_freeze, customs_clearance=reefer_ticket.customs_check,
        supplement_priority=supplement_priority,
    )


def build_variance_worksheet(desk, intake: BillIntake, source_file: str, source_sha: str):
    """基于同一冻结窗的模型、回验与可见修订，生成可签发的差异复核底稿。"""
    freeze_at = desk.reefer_revision_window.reefer_revision_frozen_at
    report: DoubleSignReviewReport = desk.double_sign_review_report
    lines: list[VarianceReviewLine] = []
    unmatched: list[QuarantinedBill] = []
    for bill in sorted(intake.bills, key=lambda item: (item.key, item.manifest_edition)):
        reefer_ticket = desk.active_reefer_tickets.get(bill.key)
        if reefer_ticket is None or reefer_ticket.manifest_edition != bill.manifest_edition:
            unmatched.append(QuarantinedBill(
                bill.key, bill.manifest_edition, bill.bill_received_at.isoformat(),
                'no_visible_ticket', '冻结窗内无可见修订（单号/修订不匹配或为未来修订）'))
            continue
        berth_assessment = desk.berth_assessments[bill.key]
        review = desk.forecasts[bill.key]
        lines.append(review_single_bill(reefer_ticket, bill, berth_assessment, review, report, freeze_at))
    # 补证行按系统裁决优先级稳定排序，其余行按单号稳定，保持同窗重算一致。
    lines.sort(key=lambda line: (line.decision != DECISION_SUPPLEMENT,
                                 -(line.supplement_priority or 0.0), line.key))
    quarantined = tuple(sorted((*intake.quarantined, *unmatched), key=lambda item: (item.key, item.manifest_edition)))
    return VarianceWorksheet(
        freeze_at=freeze_at.isoformat(), backcheck_usable=report.usable, backcheck_reason=report.reason,
        backcheck_metric=report.metric, model_label=MODEL_LABEL, target_name=TARGET_NAME,
        rate_per_hour=lines[0].hourly_rate if lines else 0.0,
        bill_source_file=source_file, bill_source_sha256=source_sha,
        lines=tuple(lines), quarantined=quarantined,
        ticket_count=len(desk.active_reefer_tickets), bill_count=len(intake.bills),
    )
