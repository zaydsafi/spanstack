"""Lexicon sentiment scoring for en, fa, ps, es, fr, de and ar.

    scorer = SentimentScorer()                    # lang="auto": all lexicons
    scorer.score("I love this, it is not bad")    # SentimentResult(...)
    scorer.score("این فیلم خیلی خوب است").label  # "positive"
    SentimentScorer(lang="ps").score("دا ډېر ښه دی").label
    SentimentScorer(lang="es").score("esta película es muy buena").label
    SentimentScorer(lang="ar").score("هذا الفيلم جيد جدا").label

These are small hand-written starter lexicons (the es/fr/de/ar ones are
drafts of 60-85 entries each including gender/inflection
variants, not reviewed corpora), not a trained
model: they know nothing about sarcasm, domain slang, morphology beyond
the listed inflections, or word order beyond a short negation window.
A negator (``not``, ``نه``, ``no``, ``pas``, ``nicht``, ``ليس`` ...) within
the three tokens before a sentiment word flips that word's polarity
(dampened by 0.9, so "not bad" is mildly positive rather than as positive
as "good"); fa/ps also allow postposed negation (خوب نیست / ښه نه دی).
Intensifiers (``very``, ``خیلی``, ``muy``, ``très``, ``sehr`` ...) scale
the next sentiment word by 1.5; Arabic جدا/كثيرا scale the word before
them instead, matching Arabic word order.  The headline ``score`` is
VADER-style normalized to (-1, 1): ``raw / sqrt(raw**2 + 15)``.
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

# --- Starter/draft lexicons below (es/fr/de/ar) ---------------------------
# Small hand-written drafts (60-85 entries each including common
# gender/number/inflection variants), NOT reviewed corpora: expect gaps in
# slang, dialect and morphology (e.g. Arabic ال- prefixed forms and most
# verb conjugations are not listed).  Keys use natural spelling; matching
# folds Latin acute/grave accents (fantástico == fantastico) but keeps
# ñ, ü/ö/ä, ç and circumflexes distinct (schön != schon, sûr != sur).
# Spanish (es).
_ES_POSITIVE = {
    "alegre": 1,
    "amable": 1,
    "amo": 2,
    "bonita": 1,
    "bonito": 1,
    "buena": 1,
    "buenas": 1,
    "bueno": 1,
    "buenos": 1,
    "bien": 1,
    "contenta": 1,
    "contento": 1,
    "deliciosa": 1,
    "delicioso": 1,
    "divertida": 1,
    "divertido": 1,
    "encanta": 2,
    "excelente": 2,
    "éxito": 1,
    "fantástica": 2,
    "fantástico": 2,
    "fácil": 1,
    "favorita": 1,
    "favorito": 1,
    "feliz": 1,
    "fuerte": 1,
    "genial": 2,
    "gracias": 1,
    "gusta": 1,
    "hermosa": 1,
    "hermoso": 1,
    "inteligente": 1,
    "limpia": 1,
    "limpio": 1,
    "maravillosa": 2,
    "maravilloso": 2,
    "mejor": 1,
    "perfecta": 2,
    "perfecto": 2,
    "rápida": 1,
    "rápido": 1,
    "sana": 1,
    "sano": 1,
    "segura": 1,
    "seguro": 1,
    "útil": 1,
}
_ES_NEGATIVE = {
    "aburrida": -1,
    "aburrido": -1,
    "decepcionada": -1,
    "decepcionado": -1,
    "débil": -1,
    "difícil": -1,
    "dolor": -1,
    "enferma": -1,
    "enfermo": -1,
    "enojada": -1,
    "enojado": -1,
    "fea": -1,
    "feo": -1,
    "fracaso": -1,
    "horrible": -2,
    "lenta": -1,
    "lento": -1,
    "mal": -1,
    "mala": -1,
    "malo": -1,
    "odio": -2,
    "peor": -1,
    "peligrosa": -1,
    "peligroso": -1,
    "pésimo": -2,
    "problema": -1,
    "rota": -1,
    "roto": -1,
    "sucia": -1,
    "sucio": -1,
    "terrible": -2,
    "triste": -1,
}
# French (fr).  Elisions are split during normalization, so l'excellent
# and n'aime match excellent/aime (n' becomes the negator ne).
_FR_POSITIVE = {
    "adorable": 1,
    "adore": 2,
    "agréable": 1,
    "aime": 1,
    "amusante": 1,
    "amusant": 1,
    "beau": 1,
    "belle": 1,
    "bien": 1,
    "bon": 1,
    "bonne": 1,
    "contente": 1,
    "content": 1,
    "délicieuse": 1,
    "délicieux": 1,
    "excellente": 2,
    "excellent": 2,
    "facile": 1,
    "favorite": 1,
    "favori": 1,
    "forte": 1,
    "fort": 1,
    "géniale": 2,
    "génial": 2,
    "gentille": 1,
    "gentil": 1,
    "heureuse": 1,
    "heureux": 1,
    "intelligente": 1,
    "intelligent": 1,
    "jolie": 1,
    "joli": 1,
    "joyeuse": 1,
    "joyeux": 1,
    "meilleure": 1,
    "meilleur": 1,
    "merci": 1,
    "merveilleuse": 2,
    "merveilleux": 2,
    "parfaite": 2,
    "parfait": 2,
    "propre": 1,
    "rapide": 1,
    "saine": 1,
    "sain": 1,
    "succès": 1,
    "sûre": 1,
    "sûr": 1,
    "utile": 1,
}
_FR_NEGATIVE = {
    "affreuse": -2,
    "affreux": -2,
    "cassée": -1,
    "cassé": -1,
    "dangereuse": -1,
    "dangereux": -1,
    "déçue": -1,
    "déçu": -1,
    "dégoûtant": -2,
    "déteste": -2,
    "difficile": -1,
    "douleur": -1,
    "échec": -1,
    "ennuyeuse": -1,
    "ennuyeux": -1,
    "faible": -1,
    "fâchée": -1,
    "fâché": -1,
    "horrible": -2,
    "laide": -1,
    "laid": -1,
    "lente": -1,
    "lent": -1,
    "malade": -1,
    "mal": -1,
    "mauvaise": -1,
    "mauvais": -1,
    "pire": -1,
    "problème": -1,
    "sale": -1,
    "terrible": -2,
    "triste": -1,
}
# German (de).  ß folds to ss (großartig == grossartig); umlauts stay
# distinct, with the oe/ae/ue digraph spellings listed for a few words.
_DE_POSITIVE = {
    "angenehm": 1,
    "ausgezeichnet": 2,
    "besser": 1,
    "beste": 2,
    "danke": 1,
    "einfach": 1,
    "erfolgreich": 1,
    "erfolg": 1,
    "fantastisch": 2,
    "freundlich": 1,
    "froh": 1,
    "gesund": 1,
    "glücklich": 1,
    "großartig": 2,
    "gut": 1,
    "gute": 1,
    "gutes": 1,
    "hervorragend": 2,
    "hilfreich": 1,
    "hübsch": 1,
    "klug": 1,
    "lecker": 1,
    "lieb": 1,
    "liebe": 2,
    "lustig": 1,
    "mag": 1,
    "nett": 1,
    "perfekt": 2,
    "sauber": 1,
    "schoen": 1,
    "schön": 1,
    "schnell": 1,
    "sicher": 1,
    "stark": 1,
    "toll": 2,
    "wunderbar": 2,
    "zufrieden": 1,
}
_DE_NEGATIVE = {
    "böse": -1,
    "dumm": -1,
    "eklig": -2,
    "enttäuscht": -1,
    "entsetzlich": -2,
    "furchtbar": -2,
    "gefährlich": -1,
    "hasse": -2,
    "hässlich": -1,
    "kaputt": -1,
    "krank": -1,
    "langsam": -1,
    "langweilig": -1,
    "misserfolg": -1,
    "müde": -1,
    "problem": -1,
    "schlecht": -1,
    "schlechte": -1,
    "schlimm": -1,
    "schlimmste": -2,
    "schmerz": -1,
    "schmutzig": -1,
    "schrecklich": -2,
    "schwach": -1,
    "schwierig": -1,
    "traurig": -1,
    "wütend": -1,
}
# Arabic (ar), Modern Standard Arabic with a couple of dialect negators
# (مش/مو).  Keys use Arabic ي/ك/ة; normalization folds them to the same
# forms as fa/ps, and hamza-less variants (احب for أحب) are listed too.
_AR_POSITIVE = {
    "أحب": 2,
    "احب": 2,
    "أفضل": 1,
    "افضل": 1,
    "آمن": 1,
    "آمنة": 1,
    "جميل": 1,
    "جميلة": 1,
    "جيد": 1,
    "جيدا": 1,
    "ذكي": 1,
    "ذكية": 1,
    "رائع": 2,
    "رائعا": 2,
    "سريع": 1,
    "سريعة": 1,
    "سعيد": 1,
    "سعيدة": 1,
    "سليم": 1,
    "شكرا": 1,
    "صحي": 1,
    "قوي": 1,
    "قوية": 1,
    "لطيف": 1,
    "لطيفة": 1,
    "لذيذ": 1,
    "لذيذة": 1,
    "مبروك": 1,
    "محبوب": 1,
    "مسرور": 1,
    "مفضل": 1,
    "مفضلة": 1,
    "مفيد": 1,
    "مفيدة": 1,
    "ممتاز": 2,
    "ممتع": 1,
    "ممتعة": 1,
    "ناجح": 1,
    "ناجحة": 1,
    "نجاح": 1,
    "نظيف": 1,
    "نظيفة": 1,
    "سهل": 1,
    "سهلة": 1,
}
_AR_NEGATIVE = {
    "أكره": -2,
    "اكره": -2,
    "ألم": -1,
    "أسوأ": -2,
    "اسوأ": -2,
    "بشع": -2,
    "بطيء": -1,
    "بطيئة": -1,
    "حزين": -1,
    "حزينة": -1,
    "خطير": -1,
    "خطيرة": -1,
    "رهيب": -2,
    "سيئ": -1,
    "سيئة": -1,
    "سيئا": -1,
    "صعب": -1,
    "صعبة": -1,
    "ضعيف": -1,
    "ضعيفة": -1,
    "غاضب": -1,
    "غاضبة": -1,
    "فظيع": -2,
    "فشل": -1,
    "قبيح": -1,
    "قبيحة": -1,
    "متسخ": -1,
    "متسخة": -1,
    "محبط": -1,
    "مخيب": -1,
    "مشكلة": -1,
    "مكسور": -1,
    "ممل": -1,
    "مملة": -1,
    "مريض": -1,
    "مريضة": -1,
}

LEXICONS: dict[str, dict[str, float]] = {
    "en": {**_EN_POSITIVE, **_EN_NEGATIVE},
    "fa": {**_FA_POSITIVE, **_FA_NEGATIVE},
    "ps": {**_PS_POSITIVE, **_PS_NEGATIVE},
    "es": {**_ES_POSITIVE, **_ES_NEGATIVE},
    "fr": {**_FR_POSITIVE, **_FR_NEGATIVE},
    "de": {**_DE_POSITIVE, **_DE_NEGATIVE},
    "ar": {**_AR_POSITIVE, **_AR_NEGATIVE},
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
    # Draft negators for the starter lexicons.  French ne...pas works
    # because pas precedes the adjective (pas bon) and n' is normalized
    # to ne before the verb (je n'aime pas -> ne aime pas).
    "es": frozenset({"no", "nunca", "jamás", "tampoco", "ni", "sin", "nada", "ningún", "ninguna"}),
    "fr": frozenset({"ne", "pas", "jamais", "non", "sans", "ni", "aucun", "aucune", "rien"}),
    "de": frozenset(
        {
            "nicht",
            "kein",
            "keine",
            "keinen",
            "keinem",
            "keiner",
            "nie",
            "niemals",
            "ohne",
            "weder",
            "nein",
        }
    ),
    # ما is deliberately omitted: it is as often "what/that" as negation.
    "ar": frozenset({"لا", "ليس", "ليست", "لم", "لن", "غير", "أبدا", "ابدا", "بدون", "مش", "مو"}),
}

_INTENSIFIERS: dict[str, frozenset[str]] = {
    "en": frozenset({"very", "really", "extremely", "so", "super"}),
    "fa": frozenset({"خیلی", "بسیار", "واقعا"}),
    "ps": frozenset({"ډېر", "ډیر", "ډېره"}),
    "es": frozenset({"muy", "realmente", "extremadamente", "tan", "súper"}),
    "fr": frozenset({"très", "vraiment", "extrêmement", "si", "super", "tellement"}),
    "de": frozenset({"sehr", "wirklich", "extrem", "so", "super", "total", "besonders"}),
    # Arabic intensifiers mostly follow the adjective (جيد جدا); they are
    # matched after the sentiment word, see _POST_INTENSIFIER_LANGS.
    "ar": frozenset({"جدا", "كثيرا", "حقا", "فعلا"}),
}

# Languages whose negation/intensifier follows the sentiment word.
_POST_NEGATION_LANGS = ("fa", "ps")
_POST_INTENSIFIER_LANGS = ("ar",)

_TOKEN_RE = re.compile(r"[^\W_]+(?:'[^\W_]+)?", re.UNICODE)
# Arabic-script presentation variants -> the forms used in the lexicons.
_NORMALIZE = str.maketrans({"ي": "ی", "ك": "ک", "ة": "ه", "ؤ": "و", "ـ": "", "’": "'"})
# French elisions: n'aime -> ne aime (keeps the negator), l'excellent ->
# excellent.  English contractions (can't, don't) do not match: the
# elided prefix must be a whole token before the apostrophe.
_ELISION_RE = re.compile(r"\b(n|l|d|j|s|m|t|c|qu)'")
# Latin combining marks folded away (acute/grave: fantástico == fantastico,
# très == tres).  Diaeresis, tilde, circumflex and cedilla are kept: they
# distinguish words (schön != schon, año, sûr != sur, déçu).
# acute, grave, macron, breve, ring, ogonek
_FOLDED_MARKS = frozenset({"\u0301", "\u0300", "\u0304", "\u0306", "\u030a", "\u0328"})


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text).translate(_NORMALIZE).lower()
    text = text.replace("ß", "ss")
    text = _ELISION_RE.sub(lambda m: "ne " if m.group(1) == "n" else "", text)
    folded: list[str] = []
    for ch in text:
        if ord(ch) < 0x300:  # Latin ranges: fold selected accents only.
            folded.extend(
                part for part in unicodedata.normalize("NFD", ch) if part not in _FOLDED_MARKS
            )
        else:
            folded.append(ch)
    text = unicodedata.normalize("NFC", "".join(folded))
    # Drop Arabic-script vowel marks and turn ZWNJ into a token boundary.
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    return text.replace("‌", " ")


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
    """Score text against the en/fa/ps/es/fr/de/ar lexicons.

    ``lang="auto"`` (default) merges all lexicons, which handles
    code-switched text (at the cost of cross-language false friends,
    e.g. es/fr ``mal``); pass a language code such as ``"es"`` to
    restrict.  The es/fr/de/ar lexicons are small starter drafts.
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
                # First lexicon wins on overlap (en, fa, ps, es, fr, de,
                # ar); known overlaps (fa/ps/ar cognates, es/fr bien/mal)
                # carry the same polarity anyway.
                self._lexicon.setdefault(_normalize(word), weight)
        self._negators = frozenset(_normalize(w) for code in langs for w in NEGATORS[code])
        # Postposed negation is a fa/ps pattern (خوب نیست), not a general one.
        self._post_negators = frozenset(
            _normalize(w) for code in _POST_NEGATION_LANGS if code in langs for w in NEGATORS[code]
        )
        self._post_negatable = frozenset(
            _normalize(w) for code in _POST_NEGATION_LANGS if code in langs for w in LEXICONS[code]
        )
        self._intensifiers = frozenset(_normalize(w) for code in langs for w in _INTENSIFIERS[code])
        # Arabic intensifiers follow the adjective (جيد جدا).
        self._post_intensifiers = frozenset(
            _normalize(w)
            for code in _POST_INTENSIFIER_LANGS
            if code in langs
            for w in _INTENSIFIERS[code]
        )
        self._post_intensifiable = frozenset(
            _normalize(w)
            for code in _POST_INTENSIFIER_LANGS
            if code in langs
            for w in LEXICONS[code]
        )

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
            intensified = any(w in self._intensifiers for w in window[-1:]) or (
                token in self._post_intensifiable
                and any(w in self._post_intensifiers for w in tokens[i + 1 : i + 2])
            )
            if intensified:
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
