from __future__ import annotations

from enum import Enum


class PipelineStage(str, Enum):
    DISCOVERED = "discovered"
    QUALIFIED = "qualified"
    DECOMPOSITION = "decomposition"
    DRAFTING = "drafting"
    REVIEW = "review"
    READY = "ready"
    SUBMITTED = "submitted"


class Priority(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class RequirementType(str, Enum):
    MANDATORY = "mandatory"
    RATED = "rated"
    INFORMATIONAL = "informational"


class ApprovalStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class AgentStatus(str, Enum):
    SUCCESS = "success"
    ERROR = "error"
    PARTIAL = "partial"
    AWAITING_APPROVAL = "awaiting_approval"
