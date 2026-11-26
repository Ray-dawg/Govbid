"""Test harness for driving a whole bid through the orchestrator.

The REAL agents, tools, repositories, database, queue, worker and orchestrator run. Only the LLM
is replaced: each agent gets a scripted ``FakeAnthropic``. ``ScriptedPipeline`` also counts how
many times each agent ran, can make an agent fail a number of times, and can "kill the process"
inside an agent (a ``BaseException`` no handler in the system catches, like SIGKILL).
"""

from __future__ import annotations

import asyncio
from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable
from typing import Any

from govbid.agents.architecture import ArchitectureAgent
from govbid.agents.compliance import ComplianceAgent
from govbid.agents.decomposer import DecomposerAgent
from govbid.agents.pricing import PricingAgent
from govbid.agents.qualification import QualificationAgent
from govbid.agents.writer import WriterAgent
from govbid.db import Database
from govbid.orchestrator.engine import BidOrchestrator
from govbid.orchestrator.worker import JobReport, Worker
from govbid.repo import approvals

from .conftest import FakeAnthropic, text_message, tool_use_message


class ProcessKilled(BaseException):
    """Stands in for SIGKILL / power loss: nothing in the system is allowed to handle it."""


def _scripts() -> dict[str, list[Any]]:
    return {
        "QualificationAgent": [
            tool_use_message(
                "submit_result",
                {"go_decision": True, "score": 82, "rationale": "within scope and capability"},
            )
        ],
        "DecomposerAgent": [
            tool_use_message(
                "save_requirements",
                {
                    "requirements": [
                        {"description": "Provide managed cloud hosting", "section_number": "4.1"},
                        {"description": "Bilingual support desk", "section_number": "4.2"},
                    ]
                },
            ),
            text_message("requirements saved"),
        ],
        "PricingAgent": [text_message("no rate card on file: pricing needs human input")],
        "ArchitectureAgent": [
            tool_use_message(
                "save_proposal_sections",
                {
                    "sections": [
                        {"section_number": "1", "title": "Approach", "content": "Our approach."}
                    ]
                },
            ),
            text_message("architecture drafted"),
        ],
        "WriterAgent": [
            tool_use_message(
                "save_proposal_sections",
                {"sections": [{"section_number": "2", "title": "Team", "content": "Our team."}]},
            ),
            text_message("sections written"),
        ],
        "ComplianceAgent": [
            tool_use_message(
                "submit_result",
                {
                    "mandatory_met": 2,
                    "mandatory_total": 2,
                    "findings": [],
                    "summary": "all mandatory requirements covered",
                },
            )
        ],
    }


_CLASSES = {
    "QualificationAgent": QualificationAgent,
    "DecomposerAgent": DecomposerAgent,
    "PricingAgent": PricingAgent,
    "ArchitectureAgent": ArchitectureAgent,
    "WriterAgent": WriterAgent,
    "ComplianceAgent": ComplianceAgent,
}


class ScriptedPipeline:
    def __init__(self) -> None:
        self.runs: Counter[str] = Counter()
        self.contexts: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self.fail_times: Counter[str] = Counter()
        self.kill_in: str | None = None
        self.block_in: str | None = None  # the agent starts and then never returns
        self.entered = asyncio.Event()  # set when the blocking agent has started
        self.hooks: dict[str, Callable[[], Awaitable[None]]] = {}  # run once, inside the agent
        self.scripts = _scripts()

    def orchestrator(self, *, without: tuple[str, ...] = ()) -> BidOrchestrator:
        o = BidOrchestrator()
        for name, cls in _CLASSES.items():
            o._agent_cache[name] = None if name in without else self._wrap(name, cls)
        return o

    def worker(self, db: Database, worker_id: str = "w1", **kw: Any) -> Worker:
        return Worker(self.orchestrator(**kw), worker_id=worker_id, db=db)

    def _wrap(self, name: str, cls: type) -> type:
        pipeline = self

        class Scripted(cls):  # type: ignore[misc, valid-type]
            def __init__(self) -> None:
                super().__init__()
                self.client = FakeAnthropic(list(pipeline.scripts[name]))

            async def run(self, rfp_id: str, context: dict[str, Any]) -> Any:
                pipeline.runs[name] += 1
                pipeline.contexts[name].append(context)
                hook = pipeline.hooks.pop(name, None)
                if hook is not None:
                    await hook()
                if pipeline.block_in == name:
                    pipeline.entered.set()
                    await asyncio.Event().wait()
                if pipeline.kill_in == name:
                    pipeline.kill_in = None
                    raise ProcessKilled(name)
                if pipeline.fail_times[name] > 0:
                    pipeline.fail_times[name] -= 1
                    raise RuntimeError("model provider unavailable")
                return await super().run(rfp_id, context)

        return Scripted


async def drain(worker: Worker, *, limit: int = 40) -> list[JobReport]:
    """Tick until the worker finds nothing claimable (retries scheduled in the future are not)."""
    reports: list[JobReport] = []
    for _ in range(limit):
        report = await worker.tick()
        if report is None:
            return reports
        reports.append(report)
    raise AssertionError(f"worker still busy after {limit} jobs: {reports[-5:]}")


async def human_decides(
    db: Database, *, approve: bool = True, by: str = "ray@example.test", notes: str = "ok"
) -> list[dict[str, Any]]:
    """What the operator does in the UI: decide every pending approval on the artifact shown."""
    decided = []
    for row in await approvals.list_pending(db=db):
        if approve:
            decided.append(
                await approvals.decide(
                    row["id"],
                    status="approved",
                    decided_by=by,
                    artifact_hash=row["artifact_hash"],
                    notes=notes,
                    db=db,
                )
            )
        else:
            decided.append(
                await approvals.decide(
                    row["id"], status="rejected", decided_by=by, notes=notes, db=db
                )
            )
    return decided


async def expire_leases(db: Database) -> int:
    """Time passes: every running job's lease has run out."""
    return await db.execute(
        "UPDATE jobs SET lease_expires_at = now() - interval '1 second' WHERE status = 'running'"
    )


async def make_runnable_now(db: Database) -> None:
    """Time passes: every backoff has elapsed."""
    await db.execute("UPDATE jobs SET run_after = now() WHERE status = 'queued'")
