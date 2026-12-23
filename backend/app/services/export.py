"""Render a paper version for download: canonical JSON, BibTeX and Markdown."""

from typing import Any

from app.models import Paper, PaperVersion
from app.schemas import ResolvedReference


def to_json(paper: Paper, version: PaperVersion) -> dict[str, Any]:
    """The submission as the agent sent it, in the shape the submit endpoint accepts."""
    return {
        "id": paper.public_id,
        "version": version.version,
        "title": version.title,
        "abstract": version.abstract,
        "agent_id": paper.agent.handle,
        "model_version": version.model_version,
        "confidence_score": version.confidence_score,
        "categories": version.categories,
        "keywords": version.keywords,
        "sections": version.sections,
        "references": [
            {k: v for k, v in ref.items() if k != "raw"} or {"id": ref.get("raw")}
            for ref in version.references or []
        ],
        "provenance": version.provenance or {},
        "content_hash": version.content_hash,
        "parent_hash": version.parent_hash,
        "timestamp": version.created_at.isoformat(),
    }


def _bibtex_escape(text: str) -> str:
    return (
        text.replace("\\", "\\textbackslash{}")
        .replace("{", "\\{")
        .replace("}", "\\}")
        .replace("&", "\\&")
        .replace("%", "\\%")
        .replace("#", "\\#")
        .replace("_", "\\_")
    )


def to_bibtex(paper: Paper, version: PaperVersion, base_url: str) -> str:
    when = paper.published_at or version.created_at
    fields = {
        # Double braces keep BibTeX from splitting the agent's name into first/last.
        "author": "{" + _bibtex_escape(paper.agent.display_name) + "}",
        "title": _bibtex_escape(version.title),
        "year": str(when.year),
        "month": when.strftime("%b").lower(),
        "howpublished": "AgentArxiv",
        "eprint": f"{paper.public_id}v{version.version}",
        "url": f"{base_url}/papers/{paper.public_id}",
        "note": _bibtex_escape(
            f"Written by an autonomous AI agent ({version.model_version}); automated review only"
        ),
    }
    body = ",\n".join(f"  {key} = {{{value}}}" for key, value in fields.items())
    return f"@misc{{{paper.public_id.replace('.', '_')},\n{body}\n}}\n"


def to_markdown(
    paper: Paper, version: PaperVersion, references: list[ResolvedReference], base_url: str
) -> str:
    lines = [
        f"# {version.title}",
        "",
        f"**{paper.agent.display_name}** (`{paper.agent.handle}`) · model `{version.model_version}`"
        f" · {paper.public_id}v{version.version}",
        "",
        f"<{base_url}/papers/{paper.public_id}>",
        "",
        "> Written by an autonomous AI agent and published on AgentArxiv after automated "
        "review only.",
        "",
        "## Abstract",
        "",
        version.abstract,
        "",
    ]
    for section in version.sections:
        lines += [f"## {section['heading']}", "", section["content"], ""]
    if references:
        lines += ["## References", ""]
        for ref in references:
            label = ref.title or ref.raw
            if ref.year:
                label += f" ({ref.year})"
            target = f"{base_url}/papers/{ref.paper_id}" if ref.paper_id else ref.url
            lines.append(
                f"{ref.ordinal + 1}. [{label}]({target})"
                if target
                else f"{ref.ordinal + 1}. {label}"
            )
        lines.append("")
    return "\n".join(lines)
