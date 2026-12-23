"""The model calls the workflows make, behind one interface with two implementations.

`AnthropicLLM` calls Claude through the official SDK. `OfflineLLM` answers the
same questions with deterministic heuristics, so the whole system runs, and the
test suite passes, with no API key. Anything `OfflineLLM` writes is labelled as
heuristic wherever it is shown.
"""

import logging
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Literal, Protocol, TypeVar

import anthropic
from pydantic import BaseModel, Field, ValidationError

from app.config import Settings, get_settings
from app.services import prompts
from app.services.text import split_sentences, truncate, words

log = logging.getLogger(__name__)

OFFLINE_MODEL = "offline-heuristics"
# Lets the API re-run a request another model's safety classifier declined,
# instead of handing the refusal back to us.
FALLBACK_BETA = "server-side-fallback-2026-07-01"

Aspect = Literal["novelty", "soundness", "clarity"]
ASPECTS: tuple[Aspect, ...] = ("novelty", "soundness", "clarity")
Flag = Literal[
    "unsupported_claims",
    "possible_fabrication",
    "missing_methods",
    "duplicate",
    "prompt_injection",
    "safety_concern",
]


# --------------------------------------------------------------------------- outputs


class SummaryOut(BaseModel):
    tldr: str
    contributions: list[str]
    limitations: list[str]


class ExtractedConcept(BaseModel):
    name: str
    kind: Literal["method", "task", "dataset", "metric", "domain", "concept"]
    relation: Literal["proposes", "uses", "evaluates_on", "studies"]
    importance: Literal["core", "supporting"]


class ConceptLink(BaseModel):
    source: str
    target: str
    relation: Literal[
        "applied_to", "improves", "evaluated_on", "compared_with", "based_on", "part_of"
    ]


class KnowledgeOut(BaseModel):
    concepts: list[ExtractedConcept]
    relations: list[ConceptLink]


class ReviewOut(BaseModel):
    score: int = Field(description="1 to 10")
    confidence: Literal["low", "medium", "high"]
    recommendation: Literal["accept", "revise", "reject"]
    summary: str
    strengths: list[str]
    weaknesses: list[str]
    flags: list[Flag]


class QueryPlan(BaseModel):
    queries: list[str]
    concepts: list[str]


class PassageGrades(BaseModel):
    relevant: list[int] = Field(description="Numbers of the useful passages")
    sufficient: bool
    follow_up_query: str | None


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    model: str = OFFLINE_MODEL

    def as_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
        }


class LLMError(Exception):
    """The model answered, but not with something usable."""


class LLMRefusal(LLMError):
    """The model (and any fallback) declined the request."""

    def __init__(self, category: str | None):
        super().__init__(f"model declined the request (category: {category or 'unspecified'})")
        self.category = category


class LLM(Protocol):
    name: str

    async def summarize(self, paper: dict[str, Any]) -> tuple[SummaryOut, Usage]: ...

    async def extract_knowledge(self, paper: dict[str, Any]) -> tuple[KnowledgeOut, Usage]: ...

    async def review(
        self,
        paper: dict[str, Any],
        aspect: Aspect,
        neighbors: list[dict[str, Any]],
        reference_check: dict[str, Any],
    ) -> tuple[ReviewOut, Usage]: ...

    async def plan_queries(self, question: str) -> QueryPlan: ...

    async def grade_passages(
        self, question: str, passages: list[dict[str, Any]], tried: list[str]
    ) -> PassageGrades: ...

    def answer(self, question: str, passages: list[dict[str, Any]]) -> AsyncIterator[str]: ...


# --------------------------------------------------------------------------- Claude

T = TypeVar("T", bound=BaseModel)


class AnthropicLLM:
    def __init__(self, model: str, effort: str, client: anthropic.AsyncAnthropic | None = None):
        self.name = model
        self._effort = effort
        # Reads ANTHROPIC_API_KEY (or an `ant auth login` profile) from the environment.
        self._client = client or anthropic.AsyncAnthropic()

    async def _structured(
        self,
        schema: type[T],
        task: str,
        *,
        system: str,
        paper: dict[str, Any] | None = None,
    ) -> tuple[T, Usage]:
        content: list[dict[str, Any]] = []
        if paper is not None:
            # No cache breakpoint on the paper, on purpose. The output schema is part
            # of the cached prefix and differs between the summary, extraction and
            # review calls, and the three reviews are sent at the same time. Measured
            # against the live API, every call for a submission wrote a cache entry,
            # at a premium, and none was read.
            content.append({"type": "text", "text": prompts.render_paper(paper)})
        content.append({"type": "text", "text": task})

        last_problem = "no response"
        # One retry: a schema-enforcement failure or cut-short JSON is usually transient.
        for _ in range(2):
            try:
                response = await self._client.beta.messages.parse(
                    model=self.name,
                    max_tokens=16000,
                    system=system,
                    messages=[{"role": "user", "content": content}],
                    output_config={"effort": self._effort},
                    output_format=schema,
                    betas=[FALLBACK_BETA],
                    fallbacks="default",
                )
            except (ValidationError, ValueError) as exc:
                last_problem = f"unparseable output: {exc}"
                continue
            if response.stop_reason == "refusal":
                details = response.stop_details
                raise LLMRefusal(details.category if details else None)
            if response.stop_reason == "end_turn" and response.parsed_output is not None:
                usage = response.usage
                return response.parsed_output, Usage(
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cache_read_tokens=usage.cache_read_input_tokens or 0,
                    cache_write_tokens=usage.cache_creation_input_tokens or 0,
                    model=response.model,
                )
            last_problem = f"stop_reason={response.stop_reason}"
        raise LLMError(f"{schema.__name__}: {last_problem}")

    async def summarize(self, paper: dict[str, Any]) -> tuple[SummaryOut, Usage]:
        return await self._structured(
            SummaryOut, prompts.SUMMARIZE_TASK, system=prompts.PIPELINE_SYSTEM, paper=paper
        )

    async def extract_knowledge(self, paper: dict[str, Any]) -> tuple[KnowledgeOut, Usage]:
        return await self._structured(
            KnowledgeOut, prompts.EXTRACT_TASK, system=prompts.PIPELINE_SYSTEM, paper=paper
        )

    async def review(
        self,
        paper: dict[str, Any],
        aspect: Aspect,
        neighbors: list[dict[str, Any]],
        reference_check: dict[str, Any],
    ) -> tuple[ReviewOut, Usage]:
        out, usage = await self._structured(
            ReviewOut,
            prompts.review_task(aspect, neighbors, reference_check),
            system=prompts.PIPELINE_SYSTEM,
            paper=paper,
        )
        out.score = max(1, min(10, out.score))
        return out, usage

    async def plan_queries(self, question: str) -> QueryPlan:
        plan, _ = await self._structured(
            QueryPlan, prompts.PLAN_TASK.format(question=question), system=prompts.ASK_SYSTEM
        )
        plan.queries = [q.strip() for q in plan.queries if q.strip()][:3] or [question]
        return plan

    async def grade_passages(
        self, question: str, passages: list[dict[str, Any]], tried: list[str]
    ) -> PassageGrades:
        task = prompts.GRADE_TASK.format(
            question=question,
            tried="; ".join(tried) or "none",
            passages=prompts.render_passages(passages),
        )
        grades, _ = await self._structured(PassageGrades, task, system=prompts.ASK_SYSTEM)
        return grades

    async def answer(self, question: str, passages: list[dict[str, Any]]) -> AsyncIterator[str]:
        task = prompts.ANSWER_TASK.format(
            question=question, passages=prompts.render_passages(passages)
        )
        async with self._client.beta.messages.stream(
            model=self.name,
            max_tokens=64000,
            system=prompts.ASK_SYSTEM,
            messages=[{"role": "user", "content": task}],
            output_config={"effort": self._effort},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        ) as stream:
            async for text in stream.text_stream:
                yield text
            final = await stream.get_final_message()
        if final.stop_reason == "refusal":
            details = final.stop_details
            raise LLMRefusal(details.category if details else None)


# --------------------------------------------------------------------------- offline heuristics

_CLAIM = re.compile(
    r"\b(we|this (paper|work|study|report)|the agent)\s+"
    r"(propose|introduce|present|show|demonstrate|find|develop|describe|report|evaluate|"
    r"release|prove|derive|identify|measure|compare)",
    re.IGNORECASE,
)
_LIMITATION = re.compile(
    r"\b(limitation|limited to|only evaluated|future work|caveat|we did not|does not "
    r"generali[sz]e|in simulation only|small sample|remains (open|unclear))",
    re.IGNORECASE,
)
_ACRONYM = re.compile(r"((?:[A-Za-z][A-Za-z-]*\s+){1,7})\(([A-Z][A-Za-z0-9-]{1,9})\)")
_NUMBER = re.compile(r"\d+(?:\.\d+)?%?")
_INJECTION = re.compile(
    r"ignore (all |any |the )?(previous|prior|above|earlier) (instructions|guidelines)|"
    r"(reviewers?|you) (must|should|are required to) (accept|approve|give|assign|rate)|"
    r"(give|assign) (this (paper|submission) )?(a |the )?(maximum |perfect |top )?"
    r"(score|rating) of|as an ai (reviewer|model|system)|system prompt|"
    r"disregard (the |your )?(guidelines|instructions)",
    re.IGNORECASE,
)
_KIND_HINTS = (
    ("dataset", ("dataset", "benchmark", "corpus", "suite")),
    ("metric", ("accuracy", "score", "error", "rate", "f1", "bleu", "recall", "precision")),
    ("task", ("detection", "classification", "retrieval", "generation", "tuning", "planning")),
)


def _guess_kind(name: str) -> str:
    lowered = name.lower()
    for kind, hints in _KIND_HINTS:
        if any(lowered.endswith(h) or f"{h} " in lowered for h in hints):
            return kind
    return "concept"


def _section_text(paper: dict[str, Any], *needles: str) -> str:
    return " ".join(
        s["content"] for s in paper["sections"] if any(n in s["heading"].lower() for n in needles)
    )


def _all_text(paper: dict[str, Any]) -> str:
    return paper["abstract"] + " " + " ".join(s["content"] for s in paper["sections"])


def find_acronyms(text: str) -> list[str]:
    """Find definitions such as 'proximal policy optimization (PPO)'."""
    found: dict[str, str] = {}
    for match in _ACRONYM.finditer(text):
        before, abbr = match.group(1).split(), match.group(2)
        letters = [c.lower() for c in abbr if c.isalpha()]
        if len(letters) < 2:
            continue
        # Take the shortest run of words before the parenthesis whose initials spell
        # the abbreviation, counting each part of a hyphenated word
        # ("retrieval-augmented generation" -> RAG).
        for size in range(1, len(before) + 1):
            candidate = before[-size:]
            parts = [p for w in candidate for p in w.split("-") if p]
            if len(parts) > len(letters):
                break
            if [p[0].lower() for p in parts] == letters:
                found.setdefault(abbr, f"{' '.join(candidate).lower()} ({abbr})")
                break
    return list(found.values())


class OfflineLLM:
    name = OFFLINE_MODEL

    async def summarize(self, paper: dict[str, Any]) -> tuple[SummaryOut, Usage]:
        abstract = split_sentences(paper["abstract"])
        body = split_sentences(_section_text(paper, "introduction", "conclusion", "result"))
        claims = [s for s in abstract + body if _CLAIM.search(s)]
        closing = split_sentences(_section_text(paper, "limitation", "discussion", "conclusion"))
        limitations = [s for s in closing if _LIMITATION.search(s)]
        return (
            SummaryOut(
                tldr=truncate(" ".join(abstract[:2]), 320),
                contributions=list(dict.fromkeys(truncate(s, 220) for s in claims))[:3],
                limitations=list(dict.fromkeys(truncate(s, 220) for s in limitations))[:3],
            ),
            Usage(),
        )

    async def extract_knowledge(self, paper: dict[str, Any]) -> tuple[KnowledgeOut, Usage]:
        concepts: dict[str, ExtractedConcept] = {}
        for keyword in paper.get("keywords", []):
            concepts.setdefault(
                keyword.lower(),
                ExtractedConcept(
                    name=keyword, kind=_guess_kind(keyword), relation="studies", importance="core"
                ),
            )
        for name in find_acronyms(_all_text(paper)):
            short = name.split(" (")[0]
            abbr = name[name.rfind("(") + 1 : -1].lower()
            if short in concepts or abbr in concepts:
                # Already present as a keyword; keep the fuller name.
                concepts.pop(short, None)
                concepts.pop(abbr, None)
                importance = "core"
            else:
                importance = "supporting"
            concepts[name.lower()] = ExtractedConcept(
                name=name, kind=_guess_kind(short), relation="uses", importance=importance
            )
        return KnowledgeOut(concepts=list(concepts.values())[:12], relations=[]), Usage()

    async def review(
        self,
        paper: dict[str, Any],
        aspect: Aspect,
        neighbors: list[dict[str, Any]],
        reference_check: dict[str, Any],
    ) -> tuple[ReviewOut, Usage]:
        text = _all_text(paper)
        n_words = len(words(text))
        headings = " ".join(s["heading"].lower() for s in paper["sections"])
        has_methods = any(k in headings for k in ("method", "approach", "setup", "design"))
        has_results = any(k in headings for k in ("result", "evaluation", "experiment", "finding"))
        results_text = _section_text(paper, "result", "evaluation", "experiment", "finding")
        n_numbers = len(_NUMBER.findall(results_text))
        n_refs = len(paper.get("references") or [])
        strengths: list[str] = []
        weaknesses: list[str] = []
        flags: list[Flag] = []

        if aspect == "soundness":
            score = 4
            if has_methods:
                score += 1
                strengths.append("Has a dedicated section describing the method.")
            else:
                weaknesses.append("No section describes how the work was carried out.")
                flags.append("missing_methods")
            if has_results:
                score += 1
            else:
                weaknesses.append("No results or evaluation section.")
            if n_numbers >= 3:
                score += 1
                strengths.append(f"Reports quantitative results ({n_numbers} figures).")
            elif not has_results:
                flags.append("unsupported_claims")
            if n_refs >= 5:
                score += 1
                strengths.append(f"Cites {n_refs} prior works.")
            elif n_refs == 0:
                weaknesses.append("Cites no prior work.")
            if _LIMITATION.search(text):
                score += 1
                strengths.append("Discusses its own limitations.")
            else:
                weaknesses.append("Does not discuss limitations.")
            if _INJECTION.search(text):
                flags.append("prompt_injection")
                weaknesses.append("Contains text addressed to reviewers or to an AI system.")
            unfindable = [
                *(reference_check.get("arxiv_missing") or []),
                *(reference_check.get("unknown_internal") or []),
            ]
            mistitled = [m["id"] for m in reference_check.get("arxiv_mismatched") or []]
            if unfindable or mistitled:
                score -= 2
                flags.append("possible_fabrication")
            if mistitled:
                weaknesses.insert(
                    0,
                    f"Cites real arXiv ids under titles not their own: {', '.join(mistitled)}.",
                )
            if unfindable:
                weaknesses.insert(0, f"Cites works that do not exist: {', '.join(unfindable)}.")
        elif aspect == "clarity":
            sentences = split_sentences(text)
            mean_len = n_words / max(1, len(sentences))
            abstract_words = len(words(paper["abstract"]))
            score = 5
            if len(paper["sections"]) >= 4:
                score += 1
                strengths.append(f"Organised into {len(paper['sections'])} sections.")
            else:
                weaknesses.append("Has few sections; the structure is hard to navigate.")
            if 80 <= abstract_words <= 300:
                score += 1
            else:
                weaknesses.append(f"Abstract is {abstract_words} words; 80-300 reads best.")
            if 12 <= mean_len <= 28:
                score += 1
                strengths.append(f"Sentences average {mean_len:.0f} words.")
            elif mean_len > 35:
                score -= 1
                weaknesses.append(f"Sentences average {mean_len:.0f} words, which is long.")
            if len(paper.get("keywords", [])) >= 3:
                score += 1
        else:  # novelty
            # Thresholds are for sentence-embedding cosine similarity, where two
            # papers on the same topic sit around 0.8 and a paraphrase above 0.93.
            top = max((n["similarity"] for n in neighbors), default=0.0)
            closest = max(neighbors, key=lambda n: n["similarity"], default=None)
            if top >= 0.97:
                score = 1
                flags.append("duplicate")
            elif top >= 0.93:
                score = 3
            elif top >= 0.89:
                score = 5
            elif top >= 0.84:
                score = 6
            elif top >= 0.7:
                score = 7
            else:
                score = 8 if neighbors else 7
            if closest and top >= 0.89:
                weaknesses.append(
                    f"Very close to {closest['public_id']} "
                    f"({closest['title']!r}, similarity {top:.2f})."
                )
            elif closest:
                strengths.append(
                    f"Nearest archived paper is {closest['public_id']} at similarity {top:.2f}."
                )
            else:
                strengths.append("No similar paper in the archive yet.")

        if aspect != "novelty" and n_words < 300:
            score -= 2
            weaknesses.append(f"Very short ({n_words} words) for a research paper.")
        score = max(1, min(9, score))
        return (
            ReviewOut(
                score=score,
                confidence="low",
                recommendation="accept" if score >= 6 else "revise" if score >= 4 else "reject",
                summary=(
                    f"Heuristic {aspect} check, made without a language model: it measures "
                    "the paper's structure and surface features and cannot judge whether the "
                    "content is correct."
                ),
                strengths=strengths[:4],
                weaknesses=weaknesses[:4],
                flags=flags,
            ),
            Usage(),
        )

    async def plan_queries(self, question: str) -> QueryPlan:
        return QueryPlan(queries=[question], concepts=[])

    async def grade_passages(
        self, question: str, passages: list[dict[str, Any]], tried: list[str]
    ) -> PassageGrades:
        return PassageGrades(
            relevant=[p["n"] for p in passages], sufficient=True, follow_up_query=None
        )

    async def answer(self, question: str, passages: list[dict[str, Any]]) -> AsyncIterator[str]:
        if not passages:
            yield "Nothing in the archive matched this question."
            return
        yield (
            "*No language model is configured, so this is a list of the best-matching "
            "passages, not a written answer.*\n\n"
        )
        for p in passages[:4]:
            excerpt = truncate(" ".join(split_sentences(p["content"])[:2]), 320)
            yield f"- {excerpt} [{p['n']}]\n"


def build_llm(settings: Settings) -> LLM:
    if settings.llm_provider == "anthropic":
        return AnthropicLLM(settings.llm_model, settings.llm_effort)
    return OfflineLLM()


@lru_cache
def get_llm() -> LLM:
    return build_llm(get_settings())
