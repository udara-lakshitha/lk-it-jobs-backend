from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

import app.crud as crud
from app.database import get_db
from app.schemas import JobResponse, PaginatedJobsResponse

router = APIRouter(prefix="/api/jobs", tags=["Jobs"])


@router.get("", response_model=PaginatedJobsResponse)
async def list_jobs(
    page: int = Query(1, ge=1),
    limit: int = Query(10, ge=1, le=100),
    domain: Optional[str] = None,
    company: Optional[str] = None,
    search: Optional[str] = None,
    source: Optional[str] = None,
    timeframe_months: Optional[int] = Query(None, ge=1, le=24),
    db: AsyncSession = Depends(get_db),
):
    return await crud.get_jobs(db, page, limit, domain, company, search, source, timeframe_months)


@router.get("/recent", response_model=List[JobResponse])
async def recent_jobs(
    days: int = Query(7, ge=1, le=90),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    return await crud.get_recent_jobs(db, days, limit)


@router.get("/{job_id}", response_model=JobResponse)
async def get_job(job_id: int, db: AsyncSession = Depends(get_db)):
    job = await crud.get_job(db, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job