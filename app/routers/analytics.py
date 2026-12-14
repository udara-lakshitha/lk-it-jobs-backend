import os
from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

import app.crud as crud
from app.database import get_db
from app.schemas import AnalyticsSummary, CompanyStat, MonthlyCount

router = APIRouter(prefix="/api/analytics", tags=["Analytics"])


def _months(value: Optional[int]) -> int:
    return value if value is not None else int(os.getenv("SCRAPE_TIMEFRAME_MONTHS", 3))


@router.get("/summary", response_model=AnalyticsSummary)
async def summary(timeframe_months: Optional[int] = Query(None, ge=1, le=24),
                  db: AsyncSession = Depends(get_db)):
    return await crud.get_analytics_summary(db, _months(timeframe_months))


@router.get("/monthly", response_model=List[MonthlyCount])
async def monthly(timeframe_months: Optional[int] = Query(None, ge=1, le=24),
                  db: AsyncSession = Depends(get_db)):
    return await crud.get_monthly_counts(db, _months(timeframe_months))


@router.get("/companies", response_model=List[CompanyStat])
async def companies(timeframe_months: Optional[int] = Query(None, ge=1, le=24),
                    search: Optional[str] = None,
                    limit: int = Query(50, ge=1, le=200),
                    db: AsyncSession = Depends(get_db)):
    return await crud.get_company_stats(db, _months(timeframe_months), search, limit)

@router.get("/compare")
async def compare(period: str = "2024-Q4",
                  timeframe_months: Optional[int] = Query(None, ge=1, le=24),
                  db: AsyncSession = Depends(get_db)):
    return await crud.get_comparison(db, period, _months(timeframe_months))