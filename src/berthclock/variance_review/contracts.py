from dataclasses import dataclass

from ..settings import VARIANCE_DECISIONS
from datetime import datetime


@dataclass(frozen=True, slots=True)
class DemurrageBill:
    """码头滞期账单（当前票的账单口径，区别于历史回执 GateReleaseSlip）。"""
    key: str
    manifest_edition: int
    bill_issued_at: datetime          # observed_at：账单事实发生点
    bill_received_at: datetime        # received_at：系统可用点，用于迟到隔离
    billed_hours: float
    billed_amount: float
    hourly_rate: float

    @property
    def identity(self) -> tuple[str, int]:
        return self.key, self.manifest_edition


@dataclass(frozen=True, slots=True)
class QuarantinedBill:
    """迟到或无法对单的账单样本，留给下一班，不进本次训练、回验与底稿。"""
    key: str
    manifest_edition: int
    bill_received_at: str
    reason: str
    detail: str

    def present(self):
        return {
            'key': self.key, 'manifest_edition': self.manifest_edition,
            'bill_received_at': self.bill_received_at, 'reason': self.reason, 'detail': self.detail,
        }


@dataclass(frozen=True, slots=True)
class BillIntake:
    bills: tuple[DemurrageBill, ...]
    quarantined: tuple[QuarantinedBill, ...]
    rejected: tuple[QuarantinedBill, ...]
    retries: int

    def counts(self):
        return {
            'accepted': len(self.bills), 'quarantined': len(self.quarantined),
            'rejected': len(self.rejected), 'retries': self.retries,
        }


@dataclass(frozen=True, slots=True)
class VarianceReviewLine:
    """逐票差异复核结论。核减小时与证据依据在同一不可变记录内落版。"""
    key: str
    manifest_edition: int
    area: str
    cohort: str
    impact: int
    decision: str
    decision_reason: str
    billed_hours: float
    billed_amount: float
    hourly_rate: float
    point_estimate: float
    lower_hours: float
    upper_hours: float
    residual_band_hours: float
    reduction_hours: float
    reduction_amount: float
    evidence_grade: str
    evidence_basis: tuple[str, ...]
    fallback: str | None
    missing_inputs: tuple[str, ...]
    extrapolated_inputs: tuple[str, ...]
    cohort_support: int
    backcheck_usable: bool
    backcheck_metric: str
    model_loss: float | None
    baseline_loss: float | None
    claim_due_at: str
    claim_hours_remaining: float
    appeal_freeze: bool
    customs_clearance: bool
    supplement_priority: float | None

    def serialize(self):
        return {
            'key': self.key, 'manifest_edition': self.manifest_edition, 'area': self.area, 'cohort': self.cohort,
            'impact': self.impact, 'decision': self.decision, 'decision_reason': self.decision_reason,
            'billed_hours': round(self.billed_hours, 4), 'billed_amount': round(self.billed_amount, 2),
            'hourly_rate': self.hourly_rate,
            'point_estimate': round(self.point_estimate, 4),
            'lower_hours': round(self.lower_hours, 4), 'upper_hours': round(self.upper_hours, 4),
            'residual_band_hours': round(self.residual_band_hours, 4),
            'reduction_hours': round(self.reduction_hours, 4),
            'reduction_amount': round(self.reduction_amount, 2),
            'evidence_grade': self.evidence_grade, 'evidence_basis': list(self.evidence_basis),
            'fallback': self.fallback, 'missing_inputs': list(self.missing_inputs),
            'extrapolated_inputs': list(self.extrapolated_inputs), 'cohort_support': self.cohort_support,
            'backcheck_usable': self.backcheck_usable, 'backcheck_metric': self.backcheck_metric,
            'model_loss': self.model_loss, 'baseline_loss': self.baseline_loss,
            'claim_due_at': self.claim_due_at, 'claim_hours_remaining': round(self.claim_hours_remaining, 2),
            'appeal_freeze': self.appeal_freeze, 'customs_clearance': self.customs_clearance,
            'supplement_priority': None if self.supplement_priority is None else round(self.supplement_priority, 4),
        }


@dataclass(frozen=True, slots=True)
class VarianceWorksheet:
    freeze_at: str
    backcheck_usable: bool
    backcheck_reason: str
    backcheck_metric: str
    model_label: str
    target_name: str
    rate_per_hour: float
    bill_source_file: str
    bill_source_sha256: str
    lines: tuple[VarianceReviewLine, ...]
    quarantined: tuple[QuarantinedBill, ...]
    ticket_count: int
    bill_count: int

    def totals(self):
        decisions = {name: 0 for name in VARIANCE_DECISIONS}
        reduction_hours = reduction_amount = 0.0
        exposed_amount = 0.0
        for line in self.lines:
            decisions[line.decision] += 1
            reduction_hours += line.reduction_hours
            reduction_amount += line.reduction_amount
            exposed_amount += line.billed_amount
        return {
            'tickets': len(self.lines), 'decisions': decisions,
            'reduction_hours': round(reduction_hours, 4),
            'reduction_amount': round(reduction_amount, 2),
            'billed_amount_total': round(exposed_amount, 2),
        }

    def serialize(self):
        return {
            'freeze_at': self.freeze_at, 'backcheck_usable': self.backcheck_usable,
            'backcheck_reason': self.backcheck_reason, 'backcheck_metric': self.backcheck_metric,
            'model': self.model_label, 'target': self.target_name,
            'rate_per_hour': self.rate_per_hour,
            'bill_source_file': self.bill_source_file, 'bill_source_sha256': self.bill_source_sha256,
            'totals': self.totals(),
            'lines': [line.serialize() for line in self.lines],
            'quarantined': [item.present() for item in self.quarantined],
            'ticket_count': self.ticket_count, 'bill_count': self.bill_count,
        }
