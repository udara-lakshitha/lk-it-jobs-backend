import asyncio
import random
import re
from datetime import datetime, timedelta
from typing import AsyncIterator, List, Optional, Set, Tuple
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from app.schemas import JobCreate
from scraper.base_parser import BaseJobParser

BASE_URL = "https://itpro.lk"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}
MAX_LIST_PAGES = 40
STOP_AFTER_OLD = 8      # stop paging after this many old jobs in a row

# ITPro's own categories (from its menu) become our dashboard "domains"
CATEGORIES = {
    "software-engineering": "Software Engineering",
    "quality-assurance": "Quality Assurance",
    "web-development": "Web Development",
    "mobile-development": "Mobile Development",
    "information-technology": "IT and Operations",
    "devops-cloud": "DevOps and Cloud",
    "ai-and-data": "AI and Data",
    "management-business": "Management and Business",
    "design-creative": "Design and Creative",
    "digital-marketing": "Digital Marketing",
    "hardware-networking": "Hardware and Networking",
    "academic": "Academic",
}
CATEGORY_HREF = re.compile(r"/jobs/([a-z-]+)/?$")

_DATE = re.compile(r"\b(\d{1,2}) ([A-Za-z]{3}) (\d{4})\b")
_AGO = re.compile(r"(\d+)\s*(minute|hour|day|week)s?\s*ago", re.I)
_POSTED_ON = re.compile(r"(?:posted|published) on (\d{1,2} [A-Za-z]{3})\.? (\d{4})", re.I)

EDU_RE = re.compile(
    r"\b(b\.?sc|m\.?sc|bachelor'?s?|master'?s?|degree|diploma|hnd|undergraduate|"
    r"undergraduates|graduate|graduates|postgraduate|nvq|a/l|o/l|advanced level|"
    r"ordinary level|professional qualification|phd)\b",
    re.I,
)
REQ_HEADS = (
    "requirement", "qualification", "looking for", "who you are", "what you'll bring",
    "what you bring", "skills", "experience", "profile", "must have", "eligibility",
    "who can apply", "toolkit",
)
STOP_HEADS = (
    "responsibilit", "what you'll do", "what you will do", "what we offer",
    "what you'll gain", "what you will gain", "benefit", "about", "how to apply",
    "career path", "work details", "work schedule", "position details", "explore",
    "before you apply", "added advantage", "nice to have", "bonus", "why join",
)


def parse_date(text: str) -> Optional[datetime]:
    m = _DATE.search(text)
    if m:
        try:
            return datetime.strptime(" ".join(m.groups()), "%d %b %Y")
        except ValueError:
            pass
    m = _AGO.search(text)
    if m:
        n, unit = int(m.group(1)), m.group(2).lower()
        delta = {"minute": timedelta(minutes=n), "hour": timedelta(hours=n),
                 "day": timedelta(days=n), "week": timedelta(weeks=n)}[unit]
        return datetime.utcnow() - delta
    low = text.lower()
    if "yesterday" in low:
        return datetime.utcnow() - timedelta(days=1)
    if "today" in low or "just now" in low:
        return datetime.utcnow()
    return None


def _clean(text: str) -> str:
    return " ".join(text.split())


class ITProParser(BaseJobParser):
    source_name = "itpro.lk"

    # ---------- networking ----------
    async def _get(self, client: httpx.AsyncClient, url: str) -> Optional[str]:
        for attempt in range(1, 4):
            try:
                resp = await client.get(url)
                if resp.status_code == 200:
                    await asyncio.sleep(0.5 + random.random() * 0.7)  # polite delay
                    return resp.text
                if resp.status_code in (403, 429):
                    print(f"[itpro] HTTP {resp.status_code} (possible block), waiting...")
                    await asyncio.sleep(10 * attempt)
                    continue
                print(f"[itpro] HTTP {resp.status_code} for {url}")
            except httpx.HTTPError as exc:
                print(f"[itpro] request error: {exc}")
            await asyncio.sleep(2 * attempt)
        return None

    # ---------- listing pages ----------
    def _parse_listing(self, html: str) -> List[Tuple[str, Optional[datetime], List[str]]]:
        soup = BeautifulSoup(html, "html.parser")
        seen, out = set(), []
        for a in soup.find_all("a", href=re.compile(r"/job/\d+/")):
            url = urljoin(BASE_URL, a["href"].split("?")[0])
            if url in seen:
                continue
            seen.add(url)
            pieces = [_clean(s) for s in a.stripped_strings]
            posted = parse_date(" ".join(pieces[1:])) if pieces else None
            out.append((url, posted, pieces))
        return out

    async def _collect(self, client, cutoff: datetime, known: Set[str]):
        todo, seen, old_streak = [], set(), 0
        for page in range(1, MAX_LIST_PAGES + 1):
            html = await self._get(client, f"{BASE_URL}/jobs?p={page}")
            if not html:
                break
            items = [i for i in self._parse_listing(html) if i[0] not in seen]
            if not items:
                break
            stop = False
            for url, posted, pieces in items:
                seen.add(url)
                if posted and posted < cutoff:
                    old_streak += 1
                    if old_streak >= STOP_AFTER_OLD:
                        stop = True
                        break
                    continue
                old_streak = 0
                if url in known:
                    continue
                todo.append((url, posted, pieces))
            print(f"[itpro] page {page}: {len(items)} listings, {len(todo)} new so far")
            if stop:
                break
        return todo

    # ---------- detail page ----------
    @staticmethod
    def _is_heading(tag, text: str) -> bool:
        if tag.name in ("h2", "h3", "h4"):
            return True
        if tag.name == "li":
            return False
        strong = tag.find(["strong", "b"])
        if strong and _clean(strong.get_text(" ", strip=True)) == text and len(text) <= 80:
            return True
        return len(text) <= 40 and text.endswith(":")

    def _description_blocks(self, soup) -> List[Tuple[str, bool]]:
        head = soup.find(lambda t: t.name in ("h2", "h3")
                         and t.get_text(strip=True).lower() == "job description")
        if head is None:
            return []
        blocks, last = [], None
        for tag in head.find_all_next(["h2", "h3", "h4", "p", "li"]):
            text = _clean(tag.get_text(" ", strip=True))
            low = text.lower()
            if tag.name in ("h2", "h3") and low.startswith(
                    ("apply for this job", "latest jobs at", "similar jobs")):
                break
            if not text or text == last:
                continue
            last = text
            blocks.append((text, self._is_heading(tag, text)))
            if len(blocks) > 400:
                break
        return blocks

    @staticmethod
    def _requirement_lines(blocks: List[Tuple[str, bool]]) -> List[str]:
        out, active = [], False
        for text, is_heading in blocks:
            low = text.lower().replace("\u2019", "'")
            if is_heading:
                if any(k in low for k in REQ_HEADS):
                    active = True
                else:
                    active = False
                if any(k in low for k in STOP_HEADS) and not any(k in low for k in REQ_HEADS):
                    active = False
                continue
            if active:
                out.append(text[:300])
        if not out:  # fallback: lines that talk about experience/skills
            key = re.compile(r"(year|experience|proficien|knowledge|skill|familiar)", re.I)
            out = [t[:300] for t, h in blocks if not h and key.search(t)][:8]
        return out[:15]

    def _parse_detail(self, html: str, url: str, listing_date: Optional[datetime],
                      pieces: List[str]) -> Optional[JobCreate]:
        soup = BeautifulSoup(html, "html.parser")
        h1 = soup.find("h1")
        title = _clean(h1.get_text(" ", strip=True)) if h1 else ""
        if not title:
            return None

        # company
        company, meta = "", ""
        comp_a = soup.find("a", attrs={"title": "Visit company website"})
        if comp_a:
            company = _clean(comp_a.get_text(" ", strip=True))
            meta = _clean(comp_a.parent.get_text(" ", strip=True)).replace(company, "", 1).strip()
        if not company and soup.title:
            m = re.match(r"^(.*) at (.*?) - ", soup.title.get_text())
            if m:
                company = _clean(m.group(2))
        if not company and len(pieces) > 1:
            company = pieces[1]
        company = company or "Unknown Company"

        # location ("Colombo • Full-time")
        location = None
        if meta and len(meta) <= 80:
            location = _clean(meta.split("•")[0]) or None
        if not location and len(pieces) > 2 and not parse_date(pieces[2]):
            location = pieces[2]

        # posted date
        page_text = soup.get_text(" ", strip=True)
        m = _POSTED_ON.search(page_text)
        posted = parse_date(" ".join(m.groups())) if m else None
        posted = posted or listing_date or datetime.utcnow()

        # domain = ITPro's own category (the last category link on the page)
        domain = "Other IT"
        for a in soup.find_all("a", href=True):
            cm = CATEGORY_HREF.search(a["href"])
            if cm and cm.group(1) in CATEGORIES:
                domain = CATEGORIES[cm.group(1)]

        # requirements
        blocks = self._description_blocks(soup)
        req_lines = self._requirement_lines(blocks)
        edu_pool = req_lines or [t for t, h in blocks if not h]
        edu = [t for t in edu_pool if EDU_RE.search(t) and len(t) <= 400]
        if not edu:
            edu = [t for t, h in blocks if not h and EDU_RE.search(t) and len(t) <= 400]
        edu = edu[:4]
        prof = [t for t in req_lines if t not in edu]

        return JobCreate(
            title=title,
            company_name=company,
            domain=domain,
            location=location or "Sri Lanka",
            education_req="\n".join(edu) or None,
            professional_req="\n".join(prof) or None,
            job_url=url,
            posted_date=posted,
            source=self.source_name,
        )

    # ---------- main entry ----------
    async def fetch_jobs(self, cutoff: datetime, known_urls: Set[str]) -> AsyncIterator[JobCreate]:
        async with httpx.AsyncClient(headers=HEADERS, timeout=30.0, follow_redirects=True) as client:
            todo = await self._collect(client, cutoff, known_urls)
            print(f"[itpro] {len(todo)} new jobs to download")
            for i, (url, listing_date, pieces) in enumerate(todo, 1):
                html = await self._get(client, url)
                if not html:
                    continue
                try:
                    job = self._parse_detail(html, url, listing_date, pieces)
                except Exception as exc:  # noqa: BLE001
                    print(f"[itpro] parse error for {url}: {exc}")
                    continue
                if job and job.posted_date >= cutoff:
                    print(f"[itpro] ({i}/{len(todo)}) {job.title} @ {job.company_name}")
                    yield job