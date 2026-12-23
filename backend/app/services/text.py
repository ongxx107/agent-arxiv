"""Small text utilities shared by chunking, the offline heuristics and concept resolution."""

import re

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])")
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9'-]*")

STOPWORDS = frozenset(
    """a about above after again against all also am an and any are as at be because been before
    being below between both but by can could did do does doing down during each few for from
    further had has have having he her here hers him his how i if in into is it its itself just
    may me might more most must my no nor not now of off on once only or other our ours out over
    own same she should so some such than that the their theirs them then there these they this
    those through to too under until up upon very was we were what when where which while who
    whom why will with would you your yours using use used via based show shows shown paper
    propose proposed present presents results result method methods approach approaches work
    study studies new one two three first second however thus therefore across within without
    our et al""".split()  # noqa: SIM905
)


def split_sentences(text: str) -> list[str]:
    text = " ".join(text.split())
    return [s.strip() for s in _SENTENCE_END.split(text) if s.strip()]


def words(text: str) -> list[str]:
    return _WORD.findall(text)


def content_words(text: str) -> list[str]:
    """Lowercased words with stopwords and one-letter tokens removed."""
    return [w for w in (t.lower() for t in words(text)) if len(w) > 1 and w not in STOPWORDS]


def normalise_name(name: str) -> str:
    """Canonical key for a concept: lowercase, single spaces, no surrounding punctuation."""
    name = re.sub(r"[\s_]+", " ", name).strip(" \t\n.,;:()[]{}\"'").lower()
    return name[:160]


def truncate(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",;:") + "…"
