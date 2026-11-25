"""Approval gates: which stage transitions require a human, and under what name.

The gate name is stored in ``approval_queue.checkpoint_type`` (constrained by migration 010).
"""

from __future__ import annotations

from dataclasses import dataclass

from govbid.models.enums import PipelineStage


@dataclass(frozen=True)
class Gate:
    checkpoint_type: str
    stage_from: PipelineStage
    stage_to: PipelineStage


GATES: dict[PipelineStage, Gate] = {
    PipelineStage.DISCOVERED: Gate(
        "qualification", PipelineStage.DISCOVERED, PipelineStage.QUALIFIED
    ),
    PipelineStage.DRAFTING: Gate("compliance", PipelineStage.DRAFTING, PipelineStage.REVIEW),
    PipelineStage.REVIEW: Gate("review", PipelineStage.REVIEW, PipelineStage.READY),
    # PipelineStage.READY -> SUBMITTED ("submission") is added in Phase 7 together with the
    # submission adapters. Until then no code path can reach SUBMITTED.
}
