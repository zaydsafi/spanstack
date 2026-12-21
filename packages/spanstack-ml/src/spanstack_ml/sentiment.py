"""Lexicon sentiment scoring for English, Dari/Persian (fa) and Pashto (ps).

    scorer = SentimentScorer()                    # lang="auto": all lexicons
    scorer.score("I love this, it is not bad")    # SentimentResult(...)
    scorer.score("این فیلم خیلی خوب است").label  # "positive"
    SentimentScorer(lang="ps").score("دا ډېر ښه دی").label

This is a small hand-written word list, not a trained model: it knows
nothing about sarcasm, domain slang or word order beyond a short negation
window.  A negator (``not``, ``نه``, ``نه`` ...) within the three tokens
before a sentiment word flips that word's polarity (dampened by 0.9, so
"not bad" is mildly positive rather than as positive as "good").
Intensifiers (``very``, ``خیلی``, ``ډېر`` ...) scale the next sentiment
word by 1.5.  The headline ``score`` is VADER-style normalized to (-1, 1):
``raw / sqrt(raw**2 + 15)``.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field

__all__ = [
    "LEXICONS",
    "NEGATORS",
    "SentimentResult",
    "SentimentScorer",
    "sentiment_score",
]

# Weights are roughly -2..2 (strong words get 2, ordinary words 1).
_EN_POSITIVE = {
    "amazing": 2,
    "awesome": 2,
    "beautiful": 1,
    "best": 2,
    "better": 1,
    "brilliant": 2,
    "clean": 1,
    "delicious": 1,
    "easy": 1,
    "enjoy": 1,
    "enjoyed": 1,
    "excellent": 2,
    "fantastic": 2,
    "fast": 1,
    "favorite": 1,
    "favourite": 1,
    "friendly": 1,
    "fun": 1,
    "glad": 1,
    "good": 1,
    "great": 2,
    "happy": 1,
    "helpful": 1,
    "kind": 1,
    "like": 1,
    "love": 2,
    "loved": 2,
    "lovely": 1,
    "nice": 1,
    "perfect": 2,
    "pleasant": 1,
    "pleased": 1,
    "safe": 1,
    "smart": 1,
    "strong": 1,
    "success": 1,
    "successful": 1,
    "thanks": 1,
    "thank": 1,
    "win": 1,
    "winning": 1,
    "wonderful": 2,
}
_EN_NEGATIVE = {
    "angry": -1,
    "awful": -2,
    "bad": -1,
    "boring": -1,
    "broken": -1,
    "dangerous": -1,
    "difficult": -1,
    "dirty": -1,
    "disappointed": -1,
    "disappointing": -1,
    "disgusting": -2,
    "fail": -1,
    "failure": -1,
    "hate": -2,
    "hated": -2,
    "horrible": -2,
    "hurt": -1,
    "pain": -1,
    "poor": -1,
    "problem": -1,
    "sad": -1,
    "sick": -1,
    "slow": -1,
    "stupid": -1,
    "terrible": -2,
    "ugly": -1,
    "weak": -1,
    "worst": -2,
    "wrong": -1,
}
# Dari / Persian (fa).  Keys are stored normalized (ی/ک, no ZWNJ compounds).
_FA_POSITIVE = {
    "آسان": 1,
    "امن": 1,
    "بهترین": 2,
    "پاک": 1,
    "تبریک": 1,
    "تمیز": 1,
    "تشکر": 1,
    "خوب": 1,
    "خوش": 1,
    "خوشحال": 1,
    "دلپذیر": 1,
    "دلنشین": 1,
    "زیبا": 1,
    "سریع": 1,
    "سلامت": 1,
    "شاد": 1,
    "عالی": 2,
    "قوی": 1,
    "لذت": 1,
    "محبوب": 1,
    "مفید": 1,
    "ممنون": 1,
    "موفق": 1,
    "موفقیت": 1,
    "مهربان": 1,
    "پیروز": 1,
    "برنده": 1,
    "هوشمند": 1,
}
_FA_NEGATIVE = {
    "افتضاح": -2,
    "بد": -1,
    "بدترین": -2,
    "بیمار": -1,
    "خراب": -1,
    "خشمگین": -1,
    "خطرناک": -1,
    "درد": -1,
    "دشوار": -1,
    "زشت": -1,
    "سخت": -1,
    "ضعیف": -1,
    "عصبانی": -1,
    "غمگین": -1,
    "کثیف": -1,
    "متنفر": -2,
    "مشکل": -1,
    "ناامید": -1,
    "ناراحت": -1,
    "ناکام": -1,
    "وحشتناک": -2,
    "آهسته": -1,
    "شکست": -1,
    "ناخوشایند": -1,
}
# Pashto (ps).
_PS_POSITIVE = {
    "اسان": 1,
    "امن": 1,
    "بریا": 1,
    "بریالی": 1,
    "پاک": 1,
    "پیاوړی": 1,
    "چټک": 1,
    "خوند": 1,
    "خوښ": 1,
    "خوشحال": 1,
    "خوشحاله": 1,
    "خوندي": 1,
    "ښکلی": 1,
    "ښه": 1,
    "روغ": 1,
    "سوله": 1,
    "عالي": 2,
    "غوره": 2,
    "ګټور": 1,
    "مبارک": 1,
    "مهربان": 1,
    "مینه": 1,
    "مننه": 1,
    "هوښیار": 1,
}
_PS_NEGATIVE = {
    "بد": -1,
    "بدرنګ": -1,
    "خراب": -1,
    "خطرناک": -1,
    "خفه": -1,
    "درد": -1,
    "ستونزه": -1,
    "ستړی": -1,
    "سخت": -1,
    "غمجن": -1,
    "غوسه": -1,
    "کرکه": -2,
    "کمزوری": -1,
    "ناامیده": -1,
    "ناروغ": -1,
    "ناکام": -1,
    "ناکامي": -1,
    "ناپاک": -1,
    "ناوړه": -1,
    "ورو": -1,
    "ډاروونکی": -1,
}

LEXICONS: dict[str, dict[str, float]] = {
    "en": {**_EN_POSITIVE, **_EN_NEGATIVE},
    "fa": {**_FA_POSITIVE, **_FA_NEGATIVE},
    "ps": {**_PS_POSITIVE, **_PS_NEGATIVE},
}

NEGATORS: dict[str, frozenset[str]] = {
    "en": frozenset(
        {
            "not",
            "no",
            "never",
            "neither",
            "nor",
            "cannot",
            "can't",
            "don't",
            "doesn't",
            "didn't",
            "isn't",
            "aren't",
            "wasn't",
            "weren't",
            "won't",
            "wouldn't",
            "shouldn't",
            "couldn't",
        }
    ),
    # نمی is the detached form of the نمی‌ prefix after ZWNJ splitting.
    "fa": frozenset({"نه", "نیست", "نیستم", "نیستی", "نبود", "نمی", "هرگز", "بدون", "نخواهد"}),
    "ps": frozenset({"نه", "نشته", "هیڅکله", "پرته", "مه"}),
}

_INTENSIFIERS: dict[str, frozenset[str]] = {
    "en": frozenset({"very", "really", "extremely", "so", "super"}),
    "fa": frozenset({"خیلی", "بسیار", "واقعا"}),
    "ps": frozenset({"ډېر", "ډیر", "ډېره"}),
}

_TOKEN_RE = re.compile(r"[^\W_]+(?:'[^\W_]+)?", re.UNICODE)
# Arabic-script presentation variants -> the forms used in the lexicons.
_NORMALIZE = str.maketrans({"ي": "ی", "ك": "ک", "ة": "ه", "ؤ": "و", "ـ": ""})


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text).translate(_NORMALIZE)
    # Drop vowel marks/diacritics and turn ZWNJ into a token boundary.
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    return text.replace("‌", " ").lower()


@dataclass
class SentimentResult:
    """Outcome of scoring one text.

    ``score`` is normalized to (-1, 1); ``raw`` is the unnormalized sum;
    ``positive``/``negative`` are the summed magnitudes on each side
    (after negation flips); ``hits`` lists ``(token, contribution)`` for
    every sentiment word that fired, in order.
    """

    score: float
    label: str  # "positive" | "negative" | "neutral"
    raw: float = 0.0
    positive: float = 0.0
    negative: float = 0.0
    hits: list[tuple[str, float]] = field(default_factory=list)


class SentimentScorer:
    """Score text against the en/fa/ps lexicons.

    ``lang="auto"`` (default) merges all three lexicons, which handles
    code-switched text; pass ``"en"``, ``"fa"`` or ``"ps"`` to restrict.
    ``threshold`` is the normalized-score magnitude a text must exceed to
    be labelled positive/negative instead of neutral.
    """

    def __init__(self, lang: str = "auto", *, threshold: float = 0.05) -> None:
        if lang != "auto" and lang not in LEXICONS:
            raise ValueError(f"lang must be 'auto' or one of {sorted(LEXICONS)}")
        self.lang = lang
        self.threshold = threshold
        langs = list(LEXICONS) if lang == "auto" else [lang]
        self._lexicon: dict[str, float] = {}
        for code in langs:
            for word, weight in LEXICONS[code].items():
                # First lexicon wins on overlap (en, then fa, then ps);
                # overlapping fa/ps words carry the same polarity anyway.
                self._lexicon.setdefault(_normalize(word), weight)
        self._negators = frozenset(_normalize(w) for code in langs for w in NEGATORS[code])
        # Postposed negation is a fa/ps pattern, not an English one.
        self._post_negators = frozenset(
            _normalize(w) for code in ("fa", "ps") if code in langs for w in NEGATORS[code]
        )
        self._post_negatable = frozenset(
            _normalize(w) for code in ("fa", "ps") if code in langs for w in LEXICONS[code]
        )
        self._intensifiers = frozenset(_normalize(w) for code in langs for w in _INTENSIFIERS[code])

    def score(self, text: str) -> SentimentResult:
        tokens = _TOKEN_RE.findall(_normalize(str(text)))
        raw = positive = negative = 0.0
        hits: list[tuple[str, float]] = []
        for i, token in enumerate(tokens):
            weight = self._lexicon.get(token)
            if weight is None:
                continue
            window = tokens[max(0, i - 3) : i]
            contribution = float(weight)
            if any(w in self._intensifiers for w in window[-1:]):
                contribution *= 1.5
            negated = any(w in self._negators for w in window)
            if not negated and token in self._post_negatable:
                following = tokens[i + 1 : i + 3]
                negated = any(w in self._post_negators for w in following)
            if negated:
                contribution = -0.9 * contribution
            raw += contribution
            if contribution > 0:
                positive += contribution
            else:
                negative += -contribution
            hits.append((token, contribution))
        normalized = raw / math.sqrt(raw * raw + 15.0) if raw else 0.0
        if normalized > self.threshold:
            label = "positive"
        elif normalized < -self.threshold:
            label = "negative"
        else:
            label = "neutral"
        return SentimentResult(
            score=normalized,
            label=label,
            raw=raw,
            positive=positive,
            negative=negative,
            hits=hits,
        )

    # Familiar aliases.
    analyze = score

    def predict(self, texts: list[str]) -> list[str]:
        return [self.score(text).label for text in texts]


def sentiment_score(text: str, lang: str = "auto") -> SentimentResult:
    """One-shot convenience wrapper around :class:`SentimentScorer`."""
    return SentimentScorer(lang).score(text)
