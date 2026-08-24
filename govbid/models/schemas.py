from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from govbid.models.enums import (
    AgentStatus,
    ApprovalStatus,
    PipelineStage,
    Priority,
    RequirementType,
)


# ---------------------------------------------------------------------------
# Core Agent Results
# ---------------------------------------------------------------------------


class AgentResult(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    agent_name: str
    rfp_id: str
    status: AgentStatus
    data: dict[str, Any] = {}
    summary: str = ""
    output: str = ""
    errors: list[str] = []
    tokens_used: int = 0
    duration_seconds: float = 0.0
    iterations: int = 0


class ComplianceFinding(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    requirement_id: str
    status: str  # met / not_met / partial
    section_ref: str = ""
    notes: str = ""


class QualificationResult(AgentResult):
    go_decision: bool
    score: float = Field(ge=0, le=100)
    risk_flags: list[str] = []
    rationale: str = ""
    requires_approval: bool = True


class ComplianceResult(AgentResult):
    passed: bool
    mandatory_met: int = 0
    mandatory_total: int = 0
    findings: list[ComplianceFinding] = []
    requires_approval: bool = True


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------


class RFP(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    id: str
    title: str
    solicitation_number: str = ""
    department: str = ""
    closing_date: str | None = None
    estimated_value: float | None = None
    naics_code: str = ""
    description: str = ""
    stage: PipelineStage = PipelineStage.DISCOVERED
    priority: Priority = Priority.MEDIUM
    created_at: str | None = None
    embedding: list[float] | None = None


class Requirement(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    id: str
    rfp_id: str
    text: str
    type: RequirementType = RequirementType.MANDATORY
    section_ref: str = ""
    met: bool = False


class ProposalSection(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    id: str
    rfp_id: str
    title: str
    content: str = ""
    order: int = 0
    page_budget: int | None = None
    status: str = "pending"


class Award(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    id: str
    title: str = ""
    vendor: str = ""
    department: str = ""
    value: float = 0.0
    award_date: str | None = None
    naics_code: str = ""
    description: str = ""
    embedding: list[float] | None = None


class ApprovalItem(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    id: str
    bid_id: str
    checkpoint_type: str
    status: ApprovalStatus = ApprovalStatus.PENDING
    agent_name: str = ""
    data: dict[str, Any] = {}
    created_at: str | None = None
    resolved_at: str | None = None
    resolved_by: str | None = None


class AgentLog(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    id: str | None = None
    agent_name: str
    rfp_id: str
    status: AgentStatus
    summary: str = ""
    tokens_used: int = 0
    duration_seconds: float = 0.0
    created_at: str | None = None
