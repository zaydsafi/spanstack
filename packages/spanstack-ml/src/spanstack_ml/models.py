"""k-nearest neighbours and linear regression (dense lists, pure Python).

    clf = KNeighborsClassifier(k=3).fit(X_train, y_train)
    clf.predict(X_test); clf.predict_proba(X_test)

    reg = LinearRegression().fit(X, y)                 # normal equations
    reg = LinearRegression(method="gradient").fit(X, y)
    reg.coef_, reg.intercept_, reg.predict(X), reg.score(X, y)  # R^2

kNN stores the training set and scans it per query (O(n) per prediction,
no spatial index) -- right for small data and teaching, not for millions
of rows.  Features are used as-is: scale them first if units differ.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

from spanstack_ml.metrics import r2_score
from spanstack_ml.text import NotFittedError, _check_matrix

__all__ = [
    "KNeighborsClassifier",
    "KNeighborsRegressor",
    "LinearRegression",
    "cosine_similarity",
    "euclidean_distance",
    "manhattan_distance",
]


def euclidean_distance(a: Sequence[float], b: Sequence[float]) -> float:
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b, strict=True)))


def manhattan_distance(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(abs(x - y) for x, y in zip(a, b, strict=True))


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    """Cosine of the angle between two vectors (0.0 if either is zero)."""
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def _cosine_distance(a: Sequence[float], b: Sequence[float]) -> float:
    return 1.0 - cosine_similarity(a, b)


_METRICS = {
    "euclidean": euclidean_distance,
    "manhattan": manhattan_distance,
    "cosine": _cosine_distance,
}


class _BaseKNN:
    def __init__(self, k: int = 3, *, metric: str = "euclidean", weights: str = "uniform") -> None:
        if k < 1:
            raise ValueError("k must be >= 1")
        if metric not in _METRICS:
            raise ValueError(f"metric must be one of {sorted(_METRICS)}")
        if weights not in ("uniform", "distance"):
            raise ValueError("weights must be 'uniform' or 'distance'")
        self.k = k
        self.metric = metric
        self.weights = weights
        self._X: list[list[float]] = []
        self._y: list[Any] = []

    def fit(self, X: Sequence[Sequence[float]], y: Sequence[Any]) -> Any:
        _check_matrix(X, y)
        if self.k > len(X):
            raise ValueError(f"k={self.k} exceeds {len(X)} training samples")
        self._X = [list(map(float, row)) for row in X]
        self._y = list(y)
        return self

    def kneighbors(self, query: Sequence[float]) -> tuple[list[float], list[int]]:
        """``(distances, training_indices)`` of the k nearest neighbours."""
        if not self._X:
            raise NotFittedError(f"{type(self).__name__} is not fitted yet")
        if len(query) != len(self._X[0]):
            raise ValueError(
                f"query has {len(query)} features, training data has {len(self._X[0])}"
            )
        distance = _METRICS[self.metric]
        ranked = sorted(
            ((distance(query, row), i) for i, row in enumerate(self._X)),
            key=lambda pair: (pair[0], pair[1]),
        )[: self.k]
        return [d for d, _ in ranked], [i for _, i in ranked]

    def _neighbour_weights(self, distances: list[float]) -> list[float]:
        if self.weights == "uniform":
            return [1.0] * len(distances)
        # Exact matches dominate completely (scikit-learn behaviour).
        if distances and distances[0] == 0:
            return [1.0 if d == 0 else 0.0 for d in distances]
        return [1.0 / d for d in distances]


class KNeighborsClassifier(_BaseKNN):
    """Majority-vote classifier; vote ties go to the label whose
    neighbours are closest in total, then to the nearest neighbour."""

    @property
    def classes_(self) -> list[Any]:
        classes: list[Any] = []
        for label in self._y:
            if label not in classes:
                classes.append(label)
        return classes

    def _votes(self, query: Sequence[float]) -> dict[Any, float]:
        distances, indices = self.kneighbors(query)
        votes: dict[Any, float] = {}
        for weight, idx in zip(self._neighbour_weights(distances), indices, strict=True):
            votes[self._y[idx]] = votes.get(self._y[idx], 0.0) + weight
        return votes

    def predict(self, X: Sequence[Sequence[float]]) -> list[Any]:
        predictions = []
        for query in X:
            distances, indices = self.kneighbors(query)
            weights = self._neighbour_weights(distances)
            votes: dict[Any, float] = {}
            distance_sum: dict[Any, float] = {}
            first_seen: dict[Any, int] = {}
            for rank, (weight, dist, idx) in enumerate(
                zip(weights, distances, indices, strict=True)
            ):
                label = self._y[idx]
                votes[label] = votes.get(label, 0.0) + weight
                distance_sum[label] = distance_sum.get(label, 0.0) + dist
                first_seen.setdefault(label, rank)
            predictions.append(
                min(
                    votes,
                    key=lambda label: (-votes[label], distance_sum[label], first_seen[label]),
                )
            )
        return predictions

    def predict_proba(self, X: Sequence[Sequence[float]]) -> list[list[float]]:
        """Vote shares, columns aligned with ``classes_``."""
        classes = self.classes_
        rows = []
        for query in X:
            votes = self._votes(query)
            total = sum(votes.values()) or 1.0
            rows.append([votes.get(label, 0.0) / total for label in classes])
        return rows


class KNeighborsRegressor(_BaseKNN):
    """Mean (or inverse-distance weighted mean) of neighbour targets."""

    def fit(self, X: Sequence[Sequence[float]], y: Sequence[float]) -> KNeighborsRegressor:
        super().fit(X, [float(v) for v in y])
        return self

    def predict(self, X: Sequence[Sequence[float]]) -> list[float]:
        predictions = []
        for query in X:
            distances, indices = self.kneighbors(query)
            weights = self._neighbour_weights(distances)
            total = sum(weights)
            predictions.append(
                sum(w * self._y[i] for w, i in zip(weights, indices, strict=True)) / total
            )
        return predictions


def _solve_linear_system(matrix: list[list[float]], rhs: list[float]) -> list[float]:
    """Gaussian elimination with partial pivoting (small dense systems)."""
    n = len(rhs)
    aug = [row[:] + [rhs[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot][col]) < 1e-12:
            raise ValueError(
                "singular design matrix (collinear features?); try ridge > 0 or drop a feature"
            )
        aug[col], aug[pivot] = aug[pivot], aug[col]
        for row in range(col + 1, n):
            factor = aug[row][col] / aug[col][col]
            for j in range(col, n + 1):
                aug[row][j] -= factor * aug[col][j]
    solution = [0.0] * n
    for row in range(n - 1, -1, -1):
        residual = aug[row][n] - sum(aug[row][j] * solution[j] for j in range(row + 1, n))
        solution[row] = residual / aug[row][row]
    return solution


class LinearRegression:
    """Ordinary least squares, by normal equations or gradient descent.

    ``method="normal"`` (default) solves ``(X^T X + ridge*I) w = X^T y``
    exactly -- best for the small feature counts this package targets.
    ``method="gradient"`` runs batch gradient descent on standardized
    features (``learning_rate``/``iterations``), converting coefficients
    back to the original scale.  ``ridge`` > 0 adds L2 regularization
    (the intercept is never penalized).
    """

    def __init__(
        self,
        *,
        method: str = "normal",
        fit_intercept: bool = True,
        ridge: float = 0.0,
        learning_rate: float = 0.1,
        iterations: int = 1000,
    ) -> None:
        if method not in ("normal", "gradient"):
            raise ValueError("method must be 'normal' or 'gradient'")
        if ridge < 0:
            raise ValueError("ridge must be >= 0")
        if learning_rate <= 0 or iterations < 1:
            raise ValueError("learning_rate must be > 0 and iterations >= 1")
        self.method = method
        self.fit_intercept = fit_intercept
        self.ridge = ridge
        self.learning_rate = learning_rate
        self.iterations = iterations
        self.coef_: list[float] = []
        self.intercept_: float = 0.0
        self.n_iter_: int = 0

    def fit(self, X: Sequence[Sequence[float]], y: Sequence[float]) -> LinearRegression:
        width = _check_matrix(X, y)
        rows = [[float(v) for v in row] for row in X]
        targets = [float(v) for v in y]
        if self.method == "normal":
            self._fit_normal(rows, targets, width)
            self.n_iter_ = 1
        else:
            self._fit_gradient(rows, targets, width)
        return self

    def _design(self, rows: list[list[float]]) -> list[list[float]]:
        if self.fit_intercept:
            return [[1.0, *row] for row in rows]
        return [row[:] for row in rows]

    def _fit_normal(self, rows: list[list[float]], targets: list[float], width: int) -> None:
        design = self._design(rows)
        size = width + (1 if self.fit_intercept else 0)
        gram = [[sum(row[i] * row[j] for row in design) for j in range(size)] for i in range(size)]
        for i in range(size):
            if self.fit_intercept and i == 0:
                continue
            gram[i][i] += self.ridge
        rhs = [
            sum(row[i] * target for row, target in zip(design, targets, strict=True))
            for i in range(size)
        ]
        solution = _solve_linear_system(gram, rhs)
        if self.fit_intercept:
            self.intercept_, self.coef_ = solution[0], solution[1:]
        else:
            self.intercept_, self.coef_ = 0.0, solution

    def _fit_gradient(self, rows: list[list[float]], targets: list[float], width: int) -> None:
        n = len(rows)
        means = [sum(row[j] for row in rows) / n for j in range(width)]
        scales = []
        for j in range(width):
            variance = sum((row[j] - means[j]) ** 2 for row in rows) / n
            scales.append(math.sqrt(variance) or 1.0)
        standardized = [[(row[j] - means[j]) / scales[j] for j in range(width)] for row in rows]
        weights = [0.0] * width
        intercept = sum(targets) / n if self.fit_intercept else 0.0
        for _ in range(self.iterations):
            grad_w = [0.0] * width
            grad_b = 0.0
            for row, target in zip(standardized, targets, strict=True):
                error = intercept + sum(w * v for w, v in zip(weights, row, strict=True))
                error -= target
                for j in range(width):
                    grad_w[j] += error * row[j]
                grad_b += error
            for j in range(width):
                penalty = self.ridge * weights[j] / scales[j] ** 2
                weights[j] -= self.learning_rate * (2.0 * grad_w[j] / n + penalty)
            if self.fit_intercept:
                intercept -= self.learning_rate * 2.0 * grad_b / n
        self.n_iter_ = self.iterations
        self.coef_ = [weights[j] / scales[j] for j in range(width)]
        if self.fit_intercept:
            self.intercept_ = intercept - sum(self.coef_[j] * means[j] for j in range(width))
        else:
            self.intercept_ = 0.0

    def predict(self, X: Sequence[Sequence[float]]) -> list[float]:
        if not self.coef_:
            raise NotFittedError("LinearRegression is not fitted yet")
        if X and len(X[0]) != len(self.coef_):
            raise ValueError(f"X has {len(X[0])} features, model was fitted with {len(self.coef_)}")
        return [
            self.intercept_ + sum(c * float(v) for c, v in zip(self.coef_, row, strict=True))
            for row in X
        ]

    def score(self, X: Sequence[Sequence[float]], y: Sequence[float]) -> float:
        """R^2 of predictions on ``X`` against ``y``."""
        return r2_score(list(y), self.predict(X))
