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
    # The final gate: a person releases THIS package, to THIS address, for real or as a rehearsal.
    # Approving it does not move the bid: the submission service does, only after a live
    # submission was actually sent (the database refuses 'submitted' otherwise).
    PipelineStage.READY: Gate(
        "submission", PipelineStage.READY, PipelineStage.SUBMITTED, PipelineStage.REVIEW
    ),
}

GATES_BY_CHECKPOINT: dict[str, Gate] = {g.checkpoint_type: g for g in GATES.values()}
