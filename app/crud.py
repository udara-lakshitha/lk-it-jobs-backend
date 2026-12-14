import os
from datetime import datetime, timedelta
from typing import List, Optional

from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Job
from app.schemas import JobCreate

from app.models import HistoricalJob


def _threshold(months: Optional[int]) -> datetime:
    if months is None:
        months = int(os.getenv("SCRAPE_TIMEFRAME_MONTHS", 3))
    return datetime.utcnow() - timedelta(days=months * 30)


async def get_jobs(
    db: AsyncSession,
    page: int = 1,
    limit: int = 10,
    domain: Optional[str] = None,
    company: Optional[str] = None,
    search: Optional[str] = None,
    source: Optional[str] = None,
    timeframe_months: Optional[int] = None,
):
    query = select(Job).where(Job.posted_date >= _threshold(timeframe_months))

    if domain:
        query = query.where(Job.domain.ilike(f"%{domain}%"))
    if company:
        query = query.where(Job.company_name.ilike(f"%{company}%"))
    if source:
        query = query.where(Job.source == source)
    if search:
        like = f"%{search}%"
        query = query.where(or_(
            Job.title.ilike(like),
            Job.company_name.ilike(like),
            Job.professional_req.ilike(like),
            Job.education_req.ilike(like),
        ))

    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar_one()

    query = (query.order_by(desc(Job.posted_date), desc(Job.id))
             .offset((page - 1) * limit).limit(limit))
    jobs = (await db.execute(query)).scalars().all()

    return {
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": (total + limit - 1) // limit if total else 1,
        "data": jobs,
    }


async def get_job(db: AsyncSession, job_id: int) -> Optional[Job]:
    return await db.get(Job, job_id)


async def get_recent_jobs(db: AsyncSession, days: int = 7, limit: int = 20):
    since = datetime.utcnow() - timedelta(days=days)
    q = (select(Job).where(Job.posted_date >= since)
         .order_by(desc(Job.posted_date), desc(Job.id)).limit(limit))
    return (await db.execute(q)).scalars().all()


async def create_job_bulk(db: AsyncSession, jobs: List[JobCreate]):
    # one entry per URL (duplicates inside a batch would crash the commit)
    unique = {j.job_url: j for j in jobs}
    if not unique:
        return 0, 0

    rows = await db.execute(select(Job).where(Job.job_url.in_(list(unique))))
    existing = {j.job_url: j for j in rows.scalars().all()}

    inserted = updated = 0
    for url, data in unique.items():
        if url in existing:
            row = existing[url]
            row.title = data.title
            row.company_name = data.company_name
            row.domain = data.domain
            row.location = data.location
            row.education_req = data.education_req
            row.professional_req = data.professional_req
            updated += 1
        else:
            payload = data.model_dump()
            if payload.get("posted_date") is None:
                payload["posted_date"] = datetime.utcnow()
            db.add(Job(**payload))
            inserted += 1

    await db.commit()
    print(f"Database sync -> inserted: {inserted} | updated: {updated}")
    return inserted, updated


async def get_analytics_summary(db: AsyncSession, timeframe_months: int):
    since = _threshold(timeframe_months)
    in_range = Job.posted_date >= since

    total_jobs = (await db.execute(
        select(func.count(Job.id)).where(in_range))).scalar_one()
    total_companies = (await db.execute(
        select(func.count(func.distinct(Job.company_name))).where(in_range))).scalar_one()

    domains = await db.execute(
        select(Job.domain, func.count(Job.id).label("count"))
        .where(in_range).group_by(Job.domain).order_by(desc("count")).limit(10))
    companies = await db.execute(
        select(Job.company_name, func.count(Job.id).label("count"))
        .where(in_range).group_by(Job.company_name).order_by(desc("count")).limit(10))

    return {
        "total_jobs": total_jobs,
        "total_companies": total_companies,
        "top_domains": [{"domain": r[0], "count": r[1]} for r in domains.all()],
        "top_companies": [{"company_name": r[0], "count": r[1]} for r in companies.all()],
    }


async def get_monthly_counts(db: AsyncSession, timeframe_months: int):
    since = _threshold(timeframe_months)
    month = func.date_trunc("month", Job.posted_date).label("month")
    rows = await db.execute(
        select(month, func.count(Job.id)).where(Job.posted_date >= since)
        .group_by(month).order_by(month))
    return [{"month": r[0].strftime("%Y-%m"), "count": r[1]} for r in rows.all()]


async def get_company_stats(db: AsyncSession, timeframe_months: int,
                            search: Optional[str] = None, limit: int = 50):
    q = (select(Job.company_name,
                func.count(Job.id).label("job_count"),
                func.max(Job.posted_date).label("latest_posted"))
         .where(Job.posted_date >= _threshold(timeframe_months)))
    if search:
        q = q.where(Job.company_name.ilike(f"%{search}%"))
    q = q.group_by(Job.company_name).order_by(desc("job_count")).limit(limit)
    return [{"company_name": r[0], "job_count": r[1], "latest_posted": r[2]}
            for r in (await db.execute(q)).all()]

async def create_historical_bulk(db: AsyncSession, jobs: List[JobCreate], period: str) -> int:
    unique = {j.job_url: j for j in jobs}
    if not unique:
        return 0
    rows = await db.execute(
        select(HistoricalJob.job_url).where(HistoricalJob.job_url.in_(list(unique))))
    existing = {r[0] for r in rows.all()}
    added = 0
    for url, data in unique.items():
        if url in existing:
            continue
        db.add(HistoricalJob(period=period, **data.model_dump()))
        added += 1
    await db.commit()
    return added


async def _domain_mix(db: AsyncSession, model, *conditions):
    total = (await db.execute(
        select(func.count(model.id)).where(*conditions))).scalar_one()
    rows = await db.execute(
        select(model.domain, func.count(model.id).label("count"))
        .where(*conditions).group_by(model.domain).order_by(desc("count")))
    domains = [{"domain": r[0], "count": r[1],
                "share": round(r[1] * 100 / total, 1) if total else 0} for r in rows.all()]
    return {"total": total, "domains": domains}


async def get_comparison(db: AsyncSession, period: str, months: int):
    now = await _domain_mix(db, Job, Job.posted_date >= _threshold(months))
    then = await _domain_mix(db, HistoricalJob, HistoricalJob.period == period)
    return {"period": period, "months": months, "now": now, "then": then}

async def get_known_urls(db: AsyncSession, source: str) -> set:
    rows = await db.execute(select(Job.job_url).where(Job.source == source))
    return {r[0] for r in rows.all()}