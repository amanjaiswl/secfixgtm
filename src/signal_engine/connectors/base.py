from dataclasses import dataclass
from typing import Protocol

import httpx


@dataclass(frozen=True)
class Posting:
    title: str
    url: str
    location: str
    department: str
    text: str  # plain-text description


class Connector(Protocol):
    ats: str

    def fetch(self, client: httpx.Client, slug: str) -> list[Posting]: ...
