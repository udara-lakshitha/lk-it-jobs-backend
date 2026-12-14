"""Usage: python -m scraper.backfill 10240 10840 2024-Q4 2024-10-01 2024-12-31"""
import asyncio
import random
import sys
from collections import Counter
from datetime import datetime, timedelta

import httpx
from bs4 import BeautifulSoup

import app.crud as crud
from app.database import AsyncSessionLocal
from scraper.sites.itpro import _POSTED_ON, BASE_URL, HEADERS, ITProParser


async def fetch(client: httpx.AsyncClient, url: str):
    for attempt in range(3):
        try:
            resp = await client.get(url)
        except httpx.HTTPError:
            await asyncio.sleep(2)
            continue
        if resp.status_code == 200:
            await asyncio.sleep(0.4 + random.random() * 0.5)   # polite delay
            return resp.text, str(resp.url)
        if resp.status_code in (403, 429):
            print(f"HTTP {resp.status_code}, waiting...")
            await asyncio.sleep(10 * (attempt + 1))
            continue
        return None, None            # 404 etc: this ID doesn't exist
    return None, None


async def save(batch, period) -> int:
    async with AsyncSessionLocal() as session:
        return await crud.create_historical_bulk(session, batch, period)


async def main(start: int, end: int, period: str, date_from: str, date_to: str):
    d_from = datetime.strptime(date_from, "%Y-%m-%d")
    d_to = datetime.strptime(date_to, "%Y-%m-%d") + timedelta(days=1)
    parser = ITProParser()
    stats, batch, saved, shown = Counter(), [], 0, 0
    first_date = last_date = None

    async with httpx.AsyncClient(headers=HEADERS, timeout=30.0, follow_redirects=True) as client:
        for n, job_id in enumerate(range(start, end + 1), 1):
            html, final_url = await fetch(client, f"{BASE_URL}/job/{job_id}/")
            if not html:
                stats["no_page"] += 1
                continue
            stats["pages"] += 1

            text = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
            if not _POSTED_ON.search(text):
                stats["date_not_found"] += 1
                if shown < 3:
                    shown += 1
                    i = text.lower().find("posted")
                    near = text[max(0, i - 80): i + 160] if i != -1 else text[:300]
                    print(f"[{job_id}] DATE NOT FOUND. Text near it: {near!r}")
                continue

            try:
                job = parser._parse_detail(html, final_url, None, [])
            except Exception as exc:  # noqa: BLE001
                stats["parse_error"] += 1
                print(f"[{job_id}] parse error: {exc}")
                continue
            if not job:
                stats["no_title"] += 1
                continue

            d = job.posted_date
            first_date = d if first_date is None or d < first_date else first_date
            last_date = d if last_date is None or d > last_date else last_date
            if not (d_from <= d < d_to):
                stats["out_of_range"] += 1
                continue

            stats["kept"] += 1
            batch.append(job)
            print(f"[{job_id}] {d:%d %b %Y} | {job.title} @ {job.company_name} | {job.domain}")
            if len(batch) >= 5:
                saved += await save(batch, period)
                batch = []

            if n % 50 == 0:
                print(f"... checked {n} IDs | {dict(stats)} | dates seen {first_date:%d %b %Y} to {last_date:%d %b %Y}"
                      if first_date else f"... checked {n} IDs | {dict(stats)}")

    if batch:
        saved += await save(batch, period)
    print(f"DONE. {dict(stats)} | saved {saved} for {period}")
    if first_date:
        print(f"Dates seen in this ID range: {first_date:%d %b %Y} to {last_date:%d %b %Y}")


if __name__ == "__main__":
    if len(sys.argv) != 6:
        sys.exit(__doc__)
    asyncio.run(main(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5]))