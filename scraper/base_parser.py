from abc import ABC, abstractmethod
from datetime import datetime
from typing import AsyncIterator, Set

from app.schemas import JobCreate


class BaseJobParser(ABC):
    source_name: str = "Base"

    @abstractmethod
    def fetch_jobs(self, cutoff: datetime, known_urls: Set[str]) -> AsyncIterator[JobCreate]:
        """Yield Sri Lankan jobs posted on or after `cutoff`, one at a time.
        Skip any URL already in `known_urls` BEFORE downloading its page."""