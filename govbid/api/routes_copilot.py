"""AI Copilot chat endpoint."""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

logger = logging.getLogger(__name__)
router = APIRouter()


class CopilotRequest(BaseModel):
    message: str
    rfp_id: str = ""
    history: list[dict] = []


@router.post("/copilot/chat")
async def copilot_chat(req: CopilotRequest):
    """Send a message to the CopilotAgent and return the response."""
    from govbid.agents.copilot import CopilotAgent

    try:
        agent = CopilotAgent()
        result = await agent.run(
            rfp_id=req.rfp_id or "",
            context={"message": req.message, "history": req.history},
        )
    except Exception as exc:
        logger.exception("CopilotAgent error")
        raise HTTPException(status_code=500, detail=str(exc))

    return {
        "response": result.output,
        "tokens_used": result.tokens_used,
    }
