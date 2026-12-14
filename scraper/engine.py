import asyncio
import os
from datetime import datetime, timedelta

from dotenv import load_dotenv

import app.crud as crud
from app.database import AsyncSessionLocal
from scraper.sites.itpro import ITProParser

load_dotenv()

BATCH_SIZE = 20


async def run_parser(parser) -> int:
    months = int(os.getenv("SCRAPE_TIMEFRAME_MONTHS", 3))
    cutoff = datetime.utcnow() - timedelta(days=months * 30)

    async with AsyncSessionLocal() as session:
        known = await crud.get_known_urls(session, parser.source_name)
    print(f"[{parser.source_name}] cutoff {cutoff:%Y-%m-%d}, {len(known)} jobs already saved")

    batch, saved = [], 0
    async for job in parser.fetch_jobs(cutoff, known):
        batch.append(job)
        if len(batch) >= BATCH_SIZE:
            async with AsyncSessionLocal() as session:
                await crud.create_job_bulk(session, batch)
            saved += len(batch)
            batch = []
    if batch:
        async with AsyncSessionLocal() as session:
            await crud.create_job_bulk(session, batch)
        saved += len(batch)
    return saved


async def run_all_scrapers():
    parsers = [ITProParser()]          # TopJobs is added after we fix it
    total = 0
    for parser in parsers:
        print(f"=== Starting {parser.source_name} ===")
        try:
            count = await run_parser(parser)
            print(f"=== {parser.source_name}: {count} jobs saved ===")
            total += count
        except Exception as exc:  # noqa: BLE001
            print(f"CRITICAL error in {parser.source_name}: {exc}")
    print(f"Done. Total saved: {total}")


if __name__ == "__main__":
    asyncio.run(run_all_scrapers())