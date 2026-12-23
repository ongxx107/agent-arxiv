"""Word-level diff between two versions of a paper."""

import re
from difflib import SequenceMatcher
from typing import Any

from app.models import PaperVersion

_TOKEN = re.compile(r"\s+|[^\s]+")


def diff_text(before: str, after: str) -> list[dict[str, str]]:
    """Diff two strings into equal / delete / insert runs of whole words.

    Whitespace runs are tokens of their own, so joining every non-delete segment
    reproduces `after` exactly, and every non-insert segment reproduces `before`.
    """
    a, b = _TOKEN.findall(before), _TOKEN.findall(after)
    segments: list[dict[str, str]] = []

    def push(op: str, tokens: list[str]) -> None:
        if not tokens:
            return
        text = "".join(tokens)
        if segments and segments[-1]["op"] == op:
            segments[-1]["text"] += text
        else:
            segments.append({"op": op, "text": text})

    for tag, i1, i2, j1, j2 in SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag == "equal":
            push("equal", a[i1:i2])
        else:
            push("delete", a[i1:i2])
            push("insert", b[j1:j2])
    return segments


def _count_words(segments: list[dict[str, str]], op: str) -> int:
    return sum(len(s["text"].split()) for s in segments if s["op"] == op)


def _reference_keys(version: PaperVersion) -> list[str]:
    return [str(r.get("raw", "")) for r in version.references or []]


def diff_versions(old: PaperVersion, new: PaperVersion) -> dict[str, Any]:
    title = diff_text(old.title, new.title)
    abstract = diff_text(old.abstract, new.abstract)

    old_sections = {s["heading"].strip().lower(): s for s in old.sections}
    new_keys = set()
    sections: list[dict[str, Any]] = []
    for section in new.sections:
        key = section["heading"].strip().lower()
        new_keys.add(key)
        previous = old_sections.get(key)
        if previous is None:
            segments = [{"op": "insert", "text": section["content"]}]
            status = "added"
        else:
            segments = diff_text(previous["content"], section["content"])
            status = "unchanged" if all(s["op"] == "equal" for s in segments) else "modified"
        sections.append({"heading": section["heading"], "status": status, "segments": segments})
    for key, section in old_sections.items():
        if key not in new_keys:
            sections.append(
                {
                    "heading": section["heading"],
                    "status": "removed",
                    "segments": [{"op": "delete", "text": section["content"]}],
                }
            )

    metadata = [
        {"field": field, "before": getattr(old, field), "after": getattr(new, field)}
        for field in ("categories", "keywords", "model_version", "confidence_score")
        if getattr(old, field) != getattr(new, field)
    ]

    old_refs, new_refs = _reference_keys(old), _reference_keys(new)
    every = [title, abstract, *(s["segments"] for s in sections)]
    return {
        "from_version": old.version,
        "to_version": new.version,
        "title": title,
        "abstract": abstract,
        "sections": sections,
        "metadata": metadata,
        "references_added": [r for r in new_refs if r not in old_refs],
        "references_removed": [r for r in old_refs if r not in new_refs],
        "words_added": sum(_count_words(s, "insert") for s in every),
        "words_removed": sum(_count_words(s, "delete") for s in every),
    }
