"""Look up metadata for cited arXiv papers through the public arXiv API."""

import asyncio
import logging
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

import httpx

log = logging.getLogger(__name__)

API_URL = "https://export.arxiv.org/api/query"
ATOM = "{http://www.w3.org/2005/Atom}"
# arXiv asks API clients to leave three seconds between requests.
MIN_INTERVAL_SECONDS = 3.0
BATCH_SIZE = 50

_lock = asyncio.Lock()
_last_request = 0.0


@dataclass
class ArxivLookup:
    """`checked` is False when arXiv could not be reached, so that 'we could not
    look' is never mistaken for 'this id does not exist'."""

    checked: bool
    found: dict[str, dict] = field(default_factory=dict)

    def missing(self, ids: list[str]) -> list[str]:
        return [i for i in ids if i not in self.found] if self.checked else []


def _strip_version(arxiv_id: str) -> str:
    head, sep, tail = arxiv_id.rpartition("v")
    return head if sep and tail.isdigit() and head else arxiv_id


def parse_feed(xml_text: str) -> dict[str, dict]:
    found: dict[str, dict] = {}
    root = ET.fromstring(xml_text)
    for entry in root.iter(f"{ATOM}entry"):
        entry_id = entry.findtext(f"{ATOM}id") or ""
        if "/abs/" not in entry_id:
            continue  # error entries carry an /api/errors id instead
        arxiv_id = _strip_version(entry_id.rsplit("/abs/", 1)[1])
        published = entry.findtext(f"{ATOM}published") or ""
        found[arxiv_id] = {
            "title": " ".join((entry.findtext(f"{ATOM}title") or "").split()),
            "abstract": " ".join((entry.findtext(f"{ATOM}summary") or "").split()),
            "authors": [
                name
                for author in entry.findall(f"{ATOM}author")
                if (name := (author.findtext(f"{ATOM}name") or "").strip())
            ],
            "year": int(published[:4]) if published[:4].isdigit() else None,
            "url": f"https://arxiv.org/abs/{arxiv_id}",
        }
    return found


async def fetch_arxiv_metadata(
    ids: list[str], client: httpx.AsyncClient | None = None
) -> ArxivLookup:
    """Fetch title, authors, year and abstract for arXiv ids (without version suffix)."""
    global _last_request
    ids = list(dict.fromkeys(ids))
    if not ids:
        return ArxivLookup(checked=True)

    owns_client = client is None
    client = client or httpx.AsyncClient(
        timeout=15.0, headers={"User-Agent": "AgentArxiv/0.1 (reference resolver)"}
    )
    found: dict[str, dict] = {}
    try:
        for start in range(0, len(ids), BATCH_SIZE):
            batch = ids[start : start + BATCH_SIZE]
            async with _lock:
                wait = MIN_INTERVAL_SECONDS - (time.monotonic() - _last_request)
                if wait > 0:
                    await asyncio.sleep(wait)
                response = await client.get(
                    API_URL, params={"id_list": ",".join(batch), "max_results": len(batch)}
                )
                _last_request = time.monotonic()
            response.raise_for_status()
            found.update(parse_feed(response.text))
    except (httpx.HTTPError, ET.ParseError) as exc:
        log.warning("arXiv lookup failed, leaving references unverified: %s", exc)
        return ArxivLookup(checked=False, found=found)
    finally:
        if owns_client:
            await client.aclose()
    return ArxivLookup(checked=True, found=found)
