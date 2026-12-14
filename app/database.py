import os
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from dotenv import load_dotenv
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import declarative_base

load_dotenv()


def _normalize(url: str) -> str:
    """Accepts a plain Neon URL and makes it work with asyncpg."""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://"):]
    parts = urlsplit(url)
    q = dict(parse_qsl(parts.query))
    q.pop("channel_binding", None)          # asyncpg rejects this
    sslmode = q.pop("sslmode", None)        # asyncpg calls it "ssl"
    if sslmode and "ssl" not in q:
        q["ssl"] = sslmode
    return urlunsplit(parts._replace(query=urlencode(q)))


DATABASE_URL = _normalize(os.getenv(
    "DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/lk_it_jobs"
))

engine = create_async_engine(DATABASE_URL, echo=False, pool_pre_ping=True)

AsyncSessionLocal = async_sessionmaker(
    bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
)

Base = declarative_base()


async def get_db():
    async with AsyncSessionLocal() as session:
        yield session