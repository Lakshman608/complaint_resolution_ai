from datetime import date
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, StrictBool

Product = Literal['Credit card', 'Checking or savings account', 'Money transfer, virtual currency, or money service']
Status = Literal['Received', 'Processing', 'Pending Approval', 'Approved', 'Rejected', 'Completed', 'Needs Specialist Review', 'Failed']


class Model(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class Facts(Model):
    transfer_date: date | None = None
    first_deposit_date: date | None = None
    notice_requirements_confirmed: StrictBool | None = None
    covered_eft_confirmed: StrictBool | None = None
    billing_error_confirmed: StrictBool | None = None
    written_notice_confirmed: StrictBool | None = None
    unable_to_complete_initial_investigation: StrictBool | None = None
    extension_requirements_confirmed: StrictBool | None = None
    extension_evidence: str | None = Field(default=None, max_length=2000)
    initiated_outside_state: StrictBool | None = None
    resolved_within_30_days: StrictBool | None = None
    # Start and end of the first TWO COMPLETE cycles after receipt of notice.
    complete_billing_cycles: list[tuple[date, date]] | None = None


class Complaint(Model):
    complaint_id: str = Field(min_length=1, max_length=100)
    complaint_description: str = Field(min_length=10, max_length=16000)
    error_reported_date: date | None = None
    transaction_type: str | None = Field(default=None, min_length=1, max_length=100)
    is_new_account: StrictBool | None = None
    synthetic_fields: list[str] = Field(default_factory=list)
    facts: Facts = Field(default_factory=Facts)

    def agent_input(self):
        return self.model_dump(mode='json')


class InputGuardResult(Model):
    complaint_id: str
    decision: Literal['Allow', 'Block']
    reason: str = Field(min_length=1, max_length=500)


class Triage(Model):
    complaint_id: str
    classification_status: Literal['Classified', 'Needs Specialist Review']
    product: Product | None
    issue: str | None
    classification_reason: str = Field(min_length=1)
    risk_indicators: list[str]
    risk_uncertain: StrictBool
    extracted_facts: list[str]


class TriageResult(Triage):
    risk: Literal['High', 'Normal']
    risk_reason: str


class DeadlineInput(Model):
    rule_id: str
    error_reported_date: date | None = None
    transaction_type: str | None = Field(default=None, min_length=1)
    is_new_account: StrictBool | None = None
    facts: Facts = Field(default_factory=Facts)


class DeadlineResult(Model):
    rule_id: str
    deadline_type: Literal['business_days', 'calendar_days', 'billing_cycles']
    start_date: date | None
    due_date: date | None = None
    maximum_due_date: date | None = None
    days_counted: int = 0
    weekends_skipped: int = 0
    holidays_skipped: list[date] = Field(default_factory=list)
    calculation_status: Literal['Success', 'Needs Specialist Review', 'Maximum Only', 'Not Required']
    explanation: str
    citations: list[str] = Field(default_factory=list)


class Citation(Model):
    paragraph_id: str
    comment_id: str | None = None
    source_url: str


class Resolution(Model):
    complaint_id: str
    resolution_status: Literal['Drafted', 'Needs Specialist Review']
    regulation: Literal['Regulation E', 'Regulation Z'] | None
    applicability_reason: str = Field(min_length=1)
    deadline: DeadlineResult | None
    draft_response: str = Field(max_length=16000)
    citations: list[Citation]


class SearchInput(Model):
    search_query: str = Field(min_length=3, max_length=2000)
    product: Product
    regulation: Literal['Regulation E', 'Regulation Z'] | None = None
    top_k: int | None = Field(default=None, ge=1, le=20)


class Approval(Model):
    decision: Literal['Approved', 'Rejected']
    reviewer: str = Field(pattern=r'^[^\s@]+@[^\s@]+\.[^\s@]+$', max_length=254)
    comments: str = Field(min_length=1, max_length=4000)
    approval_request_id: str
    draft_version: str
