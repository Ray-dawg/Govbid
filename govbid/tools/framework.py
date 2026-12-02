"""Typed tool framework.

A :class:`Tool` couples a name, a pydantic input model (``extra="forbid"``), an access level
(``read`` or ``write``) and a handler. What makes a tool *narrow*:

  * its input is validated before the handler runs; unknown fields are rejected;
  * tools never accept an ``rfp_id`` for the bid being worked on, and NEVER a tenant. The bid and
    the tenant are bound by the orchestrator through :class:`RunContext` (a context variable set by
    ``BaseAgent.run``, built from the scope the run was started in), so an agent cannot read or write
    another bid's or another business's data by being told to. Every tool call also checks that the
    scope it runs in is still the tenant the run was built for;
  * the handler can only touch the tables it is written for. There is no generic "write to
    table X" tool anywhere, and no tool touches approvals, stage state, budgets, controls,
    users, or audit tables.

Error contract with ``BaseAgent``:
  * :class:`ToolInputError`  the model sent something invalid/disallowed. The message is returned
    to the model so it can correct itself. The attempt is audited.
  * anything else            an infrastructure failure (database, provider, unreadable
    document). The run is ABORTED and reported as an error. The model never gets to "carry
    on" after a failed read or write.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError


class ToolInputError(ValueError):
    """The model supplied invalid or disallowed input. Returned to the model, not fatal."""


class ToolExecutionError(RuntimeError):
    """A tool failed for a reason that is not the model's fault. Fatal for the run."""


class StrictInput(BaseModel):
    """Base class for tool inputs: unknown fields are an error, strings are trimmed."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


Access = Literal["read", "write"]


@dataclass(frozen=True)
class RunContext:
    agent_name: str
    rfp_id: str | None
    run_id: str
    tenant_id: str = ""  # the one business this run (and every tool in it) works for
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))


_current_run: ContextVar[RunContext | None] = ContextVar("govbid_run_context", default=None)


@contextlib.contextmanager
def run_scope(ctx: RunContext) -> Iterator[RunContext]:
    token = _current_run.set(ctx)
    try:
        yield ctx
    finally:
        _current_run.reset(token)


def new_run_context(agent_name: str, rfp_id: str | None) -> RunContext:
    from govbid.db.scope import require_tenant_id
    from govbid.repo.bids import as_uuid_or_none

    rid = as_uuid_or_none(rfp_id)
    return RunContext(
        agent_name=agent_name,
        rfp_id=str(rid) if rid else None,
        run_id=uuid.uuid4().hex,
        tenant_id=str(
            require_tenant_id()
        ),  # no tenant, no run: the tools would have nothing to bind to
    )


def current_run() -> RunContext:
    ctx = _current_run.get()
    if ctx is None:
        raise ToolExecutionError("tool called outside of an agent run")
    return ctx


def bound_rfp_id() -> uuid.UUID:
    """The bid this run is bound to. Tools that need a bid call this; the model cannot choose."""
    ctx = current_run()
    if ctx.rfp_id is None:
        raise ToolInputError("this tool needs a bid, but the run is not bound to one")
    return uuid.UUID(ctx.rfp_id)


Handler = Callable[[Any], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_model: type[StrictInput]
    handler: Handler
    access: Access

    def schema(self) -> dict[str, Any]:
        js = self.input_model.model_json_schema()
        js.pop("title", None)
        return {"name": self.name, "description": self.description, "input_schema": js}

    async def execute(self, raw: dict[str, Any]) -> dict[str, Any]:
        try:
            validated = self.input_model.model_validate(raw if raw is not None else {})
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in e['loc']) or 'input'}: {e['msg']}" for e in exc.errors()
            )
            raise ToolInputError(f"invalid input for {self.name}: {problems}") from None
        ctx = _current_run.get()
        if ctx is not None:
            from govbid.db.scope import current_tenant_id

            if str(current_tenant_id()) != ctx.tenant_id:
                raise ToolExecutionError(
                    f"tool {self.name} was called outside the business its run was built for"
                )
        result = await self.handler(validated)
        if not isinstance(result, dict):
            raise ToolExecutionError(f"tool {self.name} returned a non-object result")
        return result


def unwrap_legacy(result: dict[str, Any]) -> dict[str, Any]:
    """Older helpers returned ``{"error": ...}`` instead of raising. At the agent boundary that
    is a failure, not data."""
    if isinstance(result, dict) and "error" in result and len(result) == 1:
        raise ToolExecutionError(str(result["error"]))
    return result
