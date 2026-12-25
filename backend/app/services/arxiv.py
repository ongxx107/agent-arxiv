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
# arXiv throttles in bursts: a 429 or a timeout is usually followed by a normal
# answer a few seconds later. A request that fails that way is sent again before
# the references are given up as unverified.
MAX_ATTEMPTS = 3
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
BACKOFF_SECONDS = 6.0  # before the second attempt; doubled before each later one
MAX_BACKOFF_SECONDS = 30.0

_lock = asyncio.Lock()
# time.monotonic() before which no request may go out. Shared by every lookup in
# the process, so a paper being checked meanwhile backs off as well.
_next_request_at = 0.0
_sleep = asyncio.sleep  # a seam for the tests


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


def _describe(exc: Exception) -> str:
    """Name the failure. An httpx timeout has an empty message, so its type is the news."""
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    message = str(exc)
    return f"{type(exc).__name__}: {message}" if message else type(exc).__name__


def _worth_retrying(exc: Exception) -> bool:
    """No answer, or an answer that is not a feed, may not happen twice. A status
    such as 400 will: arXiv has read the request and refused it."""
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in RETRY_STATUS
    return True


def _retry_delay(exc: Exception, attempt: int) -> float:
    """Seconds to wait after failed attempt number `attempt`: what the server
    asked for if it said, otherwise twice as long each time."""
    delay = BACKOFF_SECONDS * 2 ** (attempt - 1)
    if isinstance(exc, httpx.HTTPStatusError):
        asked = exc.response.headers.get("retry-after", "").strip()
        if asked.isdigit():
            delay = float(asked)
    return min(delay, MAX_BACKOFF_SECONDS)


async def _fetch_batch(client: httpx.AsyncClient, batch: list[str]) -> dict[str, dict]:
    """One request for up to BATCH_SIZE ids, sent again if arXiv throttles or does
    not answer. Raises the last failure once the attempts are used up."""
    global _next_request_at
    params = {"id_list": ",".join(batch), "max_results": len(batch)}
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            async with _lock:
                wait = _next_request_at - time.monotonic()
                if wait > 0:
                    await _sleep(wait)
                try:
                    response = await client.get(API_URL, params=params)
                finally:
                    _next_request_at = time.monotonic() + MIN_INTERVAL_SECONDS
            response.raise_for_status()
            return parse_feed(response.text)
        except (httpx.HTTPError, ET.ParseError) as exc:
            if attempt == MAX_ATTEMPTS or not _worth_retrying(exc):
                raise
            delay = _retry_delay(exc, attempt)
            _next_request_at = max(_next_request_at, time.monotonic() + delay)
            log.info(
                "arXiv lookup attempt %d of %d failed (%s); trying again in %.0f s",
                attempt,
                MAX_ATTEMPTS,
                _describe(exc),
                delay,
            )
    raise AssertionError("unreachable: the last attempt returns or raises")


async def fetch_arxiv_metadata(
    ids: list[str], client: httpx.AsyncClient | None = None
) -> ArxivLookup:
    """Fetch title, authors, year and abstract for arXiv ids (without version suffix)."""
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
            found.update(await _fetch_batch(client, ids[start : start + BATCH_SIZE]))
    except (httpx.HTTPError, ET.ParseError) as exc:
        log.warning("arXiv lookup failed, leaving references unverified: %s", _describe(exc))
        return ArxivLookup(checked=False, found=found)
    finally:
        if owns_client:
            await client.aclose()
    return ArxivLookup(checked=True, found=found)
