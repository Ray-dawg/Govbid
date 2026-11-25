"""AI Copilot chat endpoint."""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from govbid.api.deps import rate_limit
from govbid.config import ConfigError

logger = logging.getLogger(__name__)
router = APIRouter()


class CopilotRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    rfp_id: str = ""
    history: list[dict] = Field(default_factory=list, max_length=50)


@router.post("/copilot/chat", dependencies=[rate_limit("copilot", "RATE_LIMIT_EXPENSIVE")])
async def copilot_chat(req: CopilotRequest):
    """Send a message to the CopilotAgent and return its response."""
    from govbid.agents.copilot import CopilotAgent

    try:
        agent = CopilotAgent()
        result = await agent.run(
            rfp_id=req.rfp_id or "",
            context={"message": req.message, "history": req.history},
        )
    except ConfigError:
        raise HTTPException(status_code=503, detail="LLM is not configured") from None
    except Exception:
        logger.exception("CopilotAgent error")
        raise HTTPException(status_code=500, detail="Copilot failed") from None

    if result.status == "error":
        reason = " ".join(result.errors)
        if "KillSwitchEngaged" in reason:
            raise HTTPException(status_code=503, detail="The system is halted (kill switch)")
        if "BudgetExceeded" in reason:
            raise HTTPException(status_code=429, detail="The LLM budget is exhausted")
        raise HTTPException(status_code=502, detail="Copilot could not produce a response")
    return {"response": result.output, "tokens_used": result.tokens_used}
