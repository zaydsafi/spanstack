"""Text vectorizers and multinomial naive Bayes (pure Python, dense lists).

    vectorizer = TfidfVectorizer()
    matrix = vectorizer.fit_transform(["the cat sat", "the dog ran"])
    vectorizer.get_feature_names_out()   # ['cat', 'dog', 'ran', 'sat', 'the']

    classifier = NaiveBayesTextClassifier().fit(texts, labels)
    classifier.predict(["a great film"])          # ['positive']
    classifier.predict_proba(["a great film"])    # rows sum to 1.0

Matrices are dense ``list[list[float]]`` -- fine for small/medium corpora,
not a sparse-matrix replacement.  TF-IDF uses the smoothed idf
``ln((1 + n_docs) / (1 + df)) + 1`` (the scikit-learn convention) and
L2-normalized rows by default.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Any

__all__ = [
    "CountVectorizer",
    "MultinomialNB",
    "NaiveBayesTextClassifier",
    "NotFittedError",
    "TfidfVectorizer",
    "tokenize",
]

# Unicode word tokens; an internal apostrophe stays attached ("don't").
_TOKEN_RE = re.compile(r"[^\W_]+(?:'[^\W_]+)?", re.UNICODE)


class NotFittedError(ValueError):
    """Raised when transform/predict is called before ``fit``."""


def tokenize(text: str, *, lowercase: bool = True) -> list[str]:
    """Split ``text`` into Unicode word tokens (letters/digits, no ``_``).

    Works for Latin, Arabic-script (Dari/Pashto) and other scripts.
    Punctuation is dropped; ``"don't"`` stays one token.
    """
    if lowercase:
        text = text.lower()
    return _TOKEN_RE.findall(text)


class _BaseVectorizer:
    """Shared vocabulary handling for the count / TF-IDF vectorizers."""

    def __init__(
        self,
        *,
        lowercase: bool = True,
        min_df: int | float = 1,  # int = doc count, float = fraction
        max_features: int | None = None,
        stop_words: Iterable[str] | None = None,
    ) -> None:
        if max_features is not None and max_features < 1:
            raise ValueError("max_features must be >= 1")
        self.lowercase = lowercase
        self.min_df = min_df
        self.max_features = max_features
        self.stop_words = frozenset(w.lower() if lowercase else w for w in (stop_words or ()))
        self.vocabulary_: dict[str, int] = {}
        self._idf: list[float] = []

    # -- fitting ---------------------------------------------------------
    def fit(self, documents: Iterable[str]) -> Any:
        docs = list(documents)
        if not docs:
            raise ValueError("cannot fit a vectorizer on zero documents")
        doc_freq: Counter[str] = Counter()
        for doc in docs:
            doc_freq.update(set(self._tokens(doc)))
        threshold = self.min_df * len(docs) if isinstance(self.min_df, float) else self.min_df
        terms = [term for term, df in doc_freq.items() if df >= threshold]
        if self.max_features is not None and len(terms) > self.max_features:
            # Keep the most frequent terms; ties broken alphabetically so
            # the vocabulary is deterministic across runs/machines.
            terms.sort(key=lambda t: (-doc_freq[t], t))
            terms = terms[: self.max_features]
        terms.sort()
        if not terms:
            raise ValueError("empty vocabulary: no term survived min_df/stop_words")
        self.vocabulary_ = {term: i for i, term in enumerate(terms)}
        n_docs = len(docs)
        self._idf = [math.log((1 + n_docs) / (1 + doc_freq[term])) + 1.0 for term in terms]
        return self

    def fit_transform(self, documents: Iterable[str]) -> list[list[float]]:
        docs = list(documents)
        self.fit(docs)
        return self.transform(docs)

    # -- transforming ------------------------------------------------------
    def transform(self, documents: Iterable[str]) -> list[list[float]]:
        if not self.vocabulary_:
            raise NotFittedError(f"{type(self).__name__} is not fitted yet")
        return [self._row(doc) for doc in documents]

    def _tokens(self, doc: str) -> list[str]:
        return [
            tok
            for tok in tokenize(str(doc), lowercase=self.lowercase)
            if tok not in self.stop_words
        ]

    def _counts(self, doc: str) -> Counter[str]:
        return Counter(tok for tok in self._tokens(doc) if tok in self.vocabulary_)

    def _row(self, doc: str) -> list[float]:  # pragma: no cover - overridden
        raise NotImplementedError

    # -- introspection -----------------------------------------------------
    def get_feature_names_out(self) -> list[str]:
        """Vocabulary terms in column order."""
        if not self.vocabulary_:
            raise NotFittedError(f"{type(self).__name__} is not fitted yet")
        return sorted(self.vocabulary_, key=self.vocabulary_.__getitem__)

    @property
    def feature_names(self) -> list[str]:
        return self.get_feature_names_out()


class CountVectorizer(_BaseVectorizer):
    """Bag-of-words counts (``binary=True`` for 0/1 presence)."""

    def __init__(self, *, binary: bool = False, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.binary = binary

    def _row(self, doc: str) -> list[float]:
        row = [0.0] * len(self.vocabulary_)
        for term, count in self._counts(doc).items():
            row[self.vocabulary_[term]] = 1.0 if self.binary else float(count)
        return row


class TfidfVectorizer(_BaseVectorizer):
    """TF-IDF rows: ``tf * idf``, L2-normalized unless ``norm=None``.

    ``sublinear_tf=True`` uses ``1 + ln(tf)`` instead of the raw count.
    """

    def __init__(
        self,
        *,
        sublinear_tf: bool = False,
        norm: str | None = "l2",
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        if norm not in ("l2", None):
            raise ValueError("norm must be 'l2' or None")
        self.sublinear_tf = sublinear_tf
        self.norm = norm

    @property
    def idf_(self) -> list[float]:
        """Inverse-document-frequency weight per column."""
        if not self.vocabulary_:
            raise NotFittedError("TfidfVectorizer is not fitted yet")
        return list(self._idf)

    def _row(self, doc: str) -> list[float]:
        row = [0.0] * len(self.vocabulary_)
        for term, count in self._counts(doc).items():
            idx = self.vocabulary_[term]
            tf = 1.0 + math.log(count) if self.sublinear_tf else float(count)
            row[idx] = tf * self._idf[idx]
        if self.norm == "l2":
            length = math.sqrt(sum(v * v for v in row))
            if length > 0:
                row = [v / length for v in row]
        return row


def _check_matrix(X: Sequence[Sequence[float]], y: Sequence[Any] | None = None) -> int:
    if not X:
        raise ValueError("X must contain at least one sample")
    width = len(X[0])
    if width == 0:
        raise ValueError("X rows must not be empty")
    for row in X:
        if len(row) != width:
            raise ValueError("X rows have inconsistent lengths")
    if y is not None and len(y) != len(X):
        raise ValueError(f"X has {len(X)} samples but y has {len(y)} labels")
    return width


class MultinomialNB:
    """Multinomial naive Bayes over non-negative feature counts.

    ``alpha`` is the Laplace/Lidstone smoothing strength (must be > 0).
    Class priors are the empirical class frequencies.
    """

    def __init__(self, *, alpha: float = 1.0) -> None:
        if alpha <= 0:
            raise ValueError("alpha must be > 0")
        self.alpha = alpha
        self.classes_: list[Any] = []
        self.class_log_prior_: list[float] = []
        self.feature_log_prob_: list[list[float]] = []
        self._n_features = 0

    def fit(self, X: Sequence[Sequence[float]], y: Sequence[Any]) -> MultinomialNB:
        width = _check_matrix(X, y)
        classes: list[Any] = []
        for label in y:
            if label not in classes:
                classes.append(label)
        counts = {label: [0.0] * width for label in classes}
        totals = Counter(y)
        for row, label in zip(X, y, strict=True):
            for j, value in enumerate(row):
                if value < 0:
                    raise ValueError("MultinomialNB requires non-negative features")
                counts[label][j] += value
        self.classes_ = classes
        self._n_features = width
        n = len(y)
        self.class_log_prior_ = [math.log(totals[label] / n) for label in classes]
        self.feature_log_prob_ = []
        for label in classes:
            denom = sum(counts[label]) + self.alpha * width
            self.feature_log_prob_.append(
                [math.log((c + self.alpha) / denom) for c in counts[label]]
            )
        return self

    def _joint_log_likelihood(self, X: Sequence[Sequence[float]]) -> list[list[float]]:
        if not self.classes_:
            raise NotFittedError("MultinomialNB is not fitted yet")
        if X and len(X[0]) != self._n_features:
            raise ValueError(
                f"X has {len(X[0])} features, model was fitted with {self._n_features}"
            )
        result = []
        for row in X:
            scores = []
            for ci in range(len(self.classes_)):
                score = self.class_log_prior_[ci] + sum(
                    value * self.feature_log_prob_[ci][j] for j, value in enumerate(row) if value
                )
                scores.append(score)
            result.append(scores)
        return result

    def predict(self, X: Sequence[Sequence[float]]) -> list[Any]:
        predictions = []
        for scores in self._joint_log_likelihood(X):
            best = max(range(len(scores)), key=lambda i: scores[i])
            predictions.append(self.classes_[best])
        return predictions

    def predict_proba(self, X: Sequence[Sequence[float]]) -> list[list[float]]:
        """Posterior probabilities, columns aligned with ``classes_``."""
        rows = []
        for scores in self._joint_log_likelihood(X):
            peak = max(scores)
            exps = [math.exp(s - peak) for s in scores]
            total = sum(exps)
            rows.append([e / total for e in exps])
        return rows


class NaiveBayesTextClassifier:
    """Count vectorizer + :class:`MultinomialNB` for raw text."""

    def __init__(
        self,
        *,
        alpha: float = 1.0,
        min_df: int | float = 1,  # int = doc count, float = fraction
        max_features: int | None = None,
        stop_words: Iterable[str] | None = None,
        lowercase: bool = True,
    ) -> None:
        self.vectorizer = CountVectorizer(
            lowercase=lowercase,
            min_df=min_df,
            max_features=max_features,
            stop_words=stop_words,
        )
        self.model = MultinomialNB(alpha=alpha)

    @property
    def classes_(self) -> list[Any]:
        return self.model.classes_

    def fit(self, texts: Iterable[str], labels: Sequence[Any]) -> NaiveBayesTextClassifier:
        matrix = self.vectorizer.fit_transform(list(texts))
        self.model.fit(matrix, labels)
        return self

    def predict(self, texts: Iterable[str]) -> list[Any]:
        return self.model.predict(self.vectorizer.transform(list(texts)))

    def predict_proba(self, texts: Iterable[str]) -> list[list[float]]:
        return self.model.predict_proba(self.vectorizer.transform(list(texts)))
