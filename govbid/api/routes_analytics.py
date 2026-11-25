"""Aggregated pipeline analytics (computed in SQL)."""

from __future__ import annotations

from fastapi import APIRouter

from govbid.repo import stats as stats_repo

router = APIRouter()


@router.get("/analytics")
async def get_analytics():
    return await stats_repo.pipeline_stats()
