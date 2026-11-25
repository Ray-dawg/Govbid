"""Approval gates: which stage transitions require a human, and where a rejection sends the bid.

The gate name is stored in ``approval_queue.checkpoint_type`` (constrained by migration 010).
The database enforces the same table (migration 011, ``trigger_guard_stage``): a bid cannot
pass a gated transition without an approved, artifact-bound approval, whatever the code does.
"""

from __future__ import annotations

from dataclasses import dataclass

from govbid.models.enums import PipelineStage


@dataclass(frozen=True)
class Gate:
    checkpoint_type: str
    stage_from: PipelineStage
    stage_to: PipelineStage
    # Where a REJECTION returns the bid (with the reviewer's feedback attached).
    reject_to: PipelineStage


GATES: dict[PipelineStage, Gate] = {
    PipelineStage.DISCOVERED: Gate(
        "qualification", PipelineStage.DISCOVERED, PipelineStage.QUALIFIED, PipelineStage.DISCOVERED
    ),
    PipelineStage.DRAFTING: Gate(
        "compliance", PipelineStage.DRAFTING, PipelineStage.REVIEW, PipelineStage.DECOMPOSITION
    ),
    PipelineStage.REVIEW: Gate(
        "review", PipelineStage.REVIEW, PipelineStage.READY, PipelineStage.DRAFTING
    ),
    # PipelineStage.READY -> SUBMITTED ("submission", reject_to REVIEW) is added in Phase 7
    # together with the submission adapters. Until then no code path can reach SUBMITTED, and
    # the database refuses it regardless.
}

GATES_BY_CHECKPOINT: dict[str, Gate] = {g.checkpoint_type: g for g in GATES.values()}
