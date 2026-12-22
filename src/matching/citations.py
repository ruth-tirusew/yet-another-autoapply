"""Check that evidence the model cites really comes from the candidate's CV.

The judge is shown resume chunks, some of which are model-written (the
generalized variant paraphrases and sometimes embellishes the CV). A quote
that exists only in such a chunk would otherwise count as proof, so quotes
are verified against the text of the CV itself.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from src.db import get_profile

# Share of a quote's content words that must appear in the CV for a
# paraphrase to count as supported; below it the quote is treated as invented.
SUPPORT_MIN_FRACTION = 0.8
# A quote with fewer content words than this has to appear verbatim: two or
# three common words are "found" in any CV.
MIN_WORDS_FOR_FUZZY = 4

_STOP = frozenset(
    "a an the and or of to in on for with at by from as is are be been this that these those you your our we "
    "will can may must should have has had using use used able ability strong good excellent experience "
    "experienced knowledge understanding working work etc including such other more least years year plus".split()
)


def normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9+#]+", " ", (text or "").lower()).strip()


def content_words(text: str) -> list[str]:
    return [w for w in normalize(text).split() if len(w) > 2 and w not in _STOP]


@dataclass
class CvText:
    """The CV as plain text, ready for quote checks."""

    text: str
    normalized: str = field(init=False)
    words: frozenset[str] = field(init=False)

    def __post_init__(self) -> None:
        self.normalized = normalize(self.text)
        self.words = frozenset(content_words(self.text))

    @property
    def available(self) -> bool:
        return bool(self.normalized)

    def supports(self, quote: str) -> bool:
        """True if ``quote`` is in the CV verbatim, or a close paraphrase of it."""
        normalized_quote = normalize(quote)
        if not normalized_quote:
            return False
        # Whole-word match: bare substring would find "go" inside "mongodb".
        if f" {normalized_quote} " in f" {self.normalized} ":
            return True
        quote_words = content_words(quote)
        if len(quote_words) < MIN_WORDS_FOR_FUZZY:
            return False
        found = sum(1 for w in quote_words if w in self.words)
        return found / len(quote_words) >= SUPPORT_MIN_FRACTION


def load_cv_text(user_id: int) -> CvText:
    """Text of the user's stored CV PDF; empty (checks disabled) if it can't be read."""
    profile = get_profile(user_id) or {}
    path = profile.get("source_pdf_path") or ""
    if not path or not Path(path).exists():
        return CvText("")
    try:
        with pymupdf.open(path) as doc:
            return CvText("\n".join(page.get_text() for page in doc))
    except (RuntimeError, ValueError, OSError):
        return CvText("")
