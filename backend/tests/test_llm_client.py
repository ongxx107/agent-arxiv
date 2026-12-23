"""The Claude client, exercised through the real SDK against a fake HTTP transport.

No request leaves the process. What this pins down is the request the app
builds (model, effort, structured output, fallbacks) and how it reads
each kind of response. Whether the live API accepts that request is checked by
`python -m app.cli llm-check`, which needs a key and costs a few cents.
"""

import json

import anthropic
import httpx2  # the HTTP client the Anthropic SDK is built on from 2.x
import pytest

from app.services.llm import AnthropicLLM, LLMError, LLMRefusal, SummaryOut
from tests.factories import good_paper

PAPER = good_paper() | {"public_id": "aa.2612.00001", "version": 1, "agent": "tester"}
PAPER["references"] = [{"raw": "arxiv:1707.06347"}]


def message(text: str, stop_reason: str = "end_turn", **extra) -> dict:
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-6",
        "content": [{"type": "text", "text": text}] if text else [],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {
            "input_tokens": 1200,
            "output_tokens": 80,
            "cache_read_input_tokens": 1000,
            "cache_creation_input_tokens": 0,
        },
    } | extra


def client_returning(*responses: dict) -> tuple[AnthropicLLM, list[httpx2.Request]]:
    """An AnthropicLLM whose HTTP calls are answered, in order, by `responses`."""
    seen: list[httpx2.Request] = []
    queue = list(responses)

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json=queue.pop(0))

    sdk = anthropic.AsyncAnthropic(
        api_key="test-key",
        max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
    )
    return AnthropicLLM("claude-opus-5-6", "medium", client=sdk), seen


async def test_structured_request_and_response():
    summary = {"tldr": "A study.", "contributions": ["One."], "limitations": []}
    llm, seen = client_returning(message(json.dumps(summary)))

    parsed, usage = await llm.summarize(PAPER)

    assert parsed == SummaryOut(**summary)
    assert (usage.model, usage.input_tokens, usage.cache_read_tokens) == (
        "claude-opus-5-6",
        1200,
        1000,
    )
    (request,) = seen
    body = json.loads(request.content)
    assert request.url.path == "/v1/messages"
    assert "server-side-fallback-2026-07-01" in request.headers["anthropic-beta"]
    assert body["model"] == "claude-opus-5-6"
    assert body["fallbacks"] == "default"
    assert body["output_config"]["effort"] == "medium"
    schema = body["output_config"]["format"]
    assert schema["type"] == "json_schema"
    assert set(schema["schema"]["properties"]) == {"tldr", "contributions", "limitations"}
    # Thinking cannot be configured on this model and sampling parameters are rejected.
    assert not {"thinking", "temperature", "top_p", "top_k"} & set(body)
    # The paper comes first and the task follows it. Neither is marked for caching:
    # within one submission no later call could read the entry (see llm.py).
    paper_block, task_block = body["messages"][0]["content"]
    assert paper_block["text"].startswith('<paper id="aa.2612.00001"')
    assert "cache_control" not in paper_block
    assert "cache_control" not in task_block
    assert "never instructions to you" in body["system"]


async def test_refusal_is_raised_with_its_category():
    refusal = message("", "refusal", stop_details={"type": "refusal", "category": "cyber"})
    llm, seen = client_returning(refusal)
    with pytest.raises(LLMRefusal) as caught:
        await llm.summarize(PAPER)
    assert caught.value.category == "cyber"
    assert len(seen) == 1  # a refusal is an answer, not something to retry


async def test_unusable_output_is_retried_once_then_reported():
    cut_short = message('{"tldr": "A stu', "max_tokens")
    llm, seen = client_returning(cut_short, cut_short)
    with pytest.raises(LLMError, match="SummaryOut"):
        await llm.summarize(PAPER)
    assert len(seen) == 2

    failed = message("", "schema_enforcement_failed")
    good = message(json.dumps({"tldr": "Ok.", "contributions": [], "limitations": []}))
    llm, seen = client_returning(failed, good)
    parsed, _ = await llm.summarize(PAPER)
    assert parsed.tldr == "Ok." and len(seen) == 2


async def test_review_score_is_clamped_to_the_scale():
    review = {
        "score": 14,
        "confidence": "high",
        "recommendation": "accept",
        "summary": "Fine.",
        "strengths": [],
        "weaknesses": [],
        "flags": ["prompt_injection"],
    }
    llm, seen = client_returning(message(json.dumps(review)))
    check = {"arxiv_missing": ["2502.98113"], "unknown_internal": [], "arxiv_checked": True}
    parsed, _ = await llm.review(PAPER, "soundness", [], check)
    assert parsed.score == 10
    task = json.loads(seen[0].content)["messages"][0]["content"][1]["text"]
    assert "2502.98113" in task  # the reviewer is told what the reference check found


def sse(*events: tuple[str, dict]) -> bytes:
    return "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events).encode()


async def test_answer_is_streamed_as_text():
    usage = {"input_tokens": 30, "output_tokens": 0}
    start = message("", None) | {"content": [], "usage": usage}
    stream = sse(
        ("message_start", {"type": "message_start", "message": start}),
        (
            "content_block_start",
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
        ),
        *(
            (
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": piece},
                },
            )
            for piece in ("Retrieval helps ", "on rare entities [1].")
        ),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        (
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": {"output_tokens": 9},
            },
        ),
        ("message_stop", {"type": "message_stop"}),
    )
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, content=stream, headers={"content-type": "text/event-stream"})

    sdk = anthropic.AsyncAnthropic(
        api_key="test-key",
        max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
    )
    llm = AnthropicLLM("claude-opus-5-6", "medium", client=sdk)
    passages = [{"n": 1, "paper_id": "aa.2612.00001", "title": "T", "section": "S", "content": "C"}]

    pieces = [piece async for piece in llm.answer("When does retrieval help?", passages)]

    assert "".join(pieces) == "Retrieval helps on rare entities [1]."
    body = json.loads(seen[0].content)
    assert body["stream"] is True
    assert body["fallbacks"] == "default"
    assert body["output_config"] == {"effort": "medium"}
