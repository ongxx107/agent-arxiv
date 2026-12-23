import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import anthropic
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.api.deps import RateLimit, get_deps
from app.schemas import AskRequest
from app.services.llm import LLMError, LLMRefusal
from app.workflows.deps import Deps

log = logging.getLogger(__name__)
router = APIRouter(tags=["ask"])
_ask_limit = RateLimit(limit=12, window_seconds=60)


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _describe(exc: Exception) -> str:
    """A message safe to show a reader. Most specific failure first."""
    if isinstance(exc, LLMRefusal):
        return "The model declined to answer this question."
    if isinstance(exc, anthropic.AuthenticationError):
        return "The language model is not configured correctly (authentication failed)."
    if isinstance(exc, anthropic.RateLimitError):
        return "The language model is rate limited right now. Try again in a moment."
    if isinstance(exc, anthropic.APIStatusError):
        return f"The language model returned an error ({exc.status_code})."
    if isinstance(exc, anthropic.APIConnectionError):
        return "Could not reach the language model."
    if isinstance(exc, LLMError):
        return "The language model returned an unusable response."
    return "Something went wrong while answering."


@router.post(
    "/ask",
    summary="Ask a question of the archive",
    dependencies=[Depends(_ask_limit)],
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {"text/event-stream": {}},
            "description": "Server-sent events: `step` (one per stage of the retrieval "
            "workflow), `sources`, `token` (answer text as it is written), then `done` "
            "or `error`.",
        }
    },
)
async def ask(
    body: AskRequest, request: Request, deps: Deps = Depends(get_deps)
) -> StreamingResponse:
    """Answers from the published papers only, citing the passages it used.

    The answer comes from a LangGraph workflow that plans queries, retrieves
    passages with hybrid search, widens the net through the knowledge graph,
    grades what it found, and searches once more if that was not enough.
    """
    graph = request.app.state.ask_graph

    async def events() -> AsyncIterator[str]:
        final: dict[str, Any] = {}
        try:
            async for mode, chunk in graph.astream(
                {"question": body.question.strip()},
                context=deps,
                stream_mode=["custom", "values"],
            ):
                if mode == "custom":
                    payload = dict(chunk)
                    yield _sse(payload.pop("event"), payload)
                else:
                    final = chunk
            yield _sse(
                "done",
                {
                    "model": deps.llm.name,
                    "answer": final.get("answer", ""),
                    "sources": final.get("sources", []),
                    "queries": final.get("queries", []),
                },
            )
        except Exception as exc:
            log.exception("ask failed")
            yield _sse("error", {"message": _describe(exc)})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        # Tell nginx not to buffer, or tokens arrive all at once at the end.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
