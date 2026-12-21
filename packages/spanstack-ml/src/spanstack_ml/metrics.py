"""Classification/regression metrics and a seeded train/test split.

accuracy_score(y_true, y_pred)
precision_score(y_true, y_pred, average="macro")
confusion_matrix(y_true, y_pred)          # rows=true, cols=predicted
root_mean_squared_error(y_true, y_pred); r2_score(y_true, y_pred)

X_train, X_test, y_train, y_test = train_test_split(X, y, seed=42)
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from typing import Any

__all__ = [
    "accuracy_score",
    "classification_report",
    "confusion_matrix",
    "f1_score",
    "mean_absolute_error",
    "mean_squared_error",
    "precision_score",
    "r2_score",
    "recall_score",
    "root_mean_squared_error",
    "train_test_split",
]


def _check_pair(y_true: Sequence[Any], y_pred: Sequence[Any]) -> None:
    if len(y_true) != len(y_pred):
        raise ValueError(f"y_true has {len(y_true)} items, y_pred has {len(y_pred)}")
    if not y_true:
        raise ValueError("metrics need at least one sample")


def _labels(y_true: Sequence[Any], y_pred: Sequence[Any]) -> list[Any]:
    labels: list[Any] = []
    for value in list(y_true) + list(y_pred):
        if value not in labels:
            labels.append(value)
    return labels


def accuracy_score(y_true: Sequence[Any], y_pred: Sequence[Any]) -> float:
    _check_pair(y_true, y_pred)
    correct = sum(1 for a, b in zip(y_true, y_pred, strict=True) if a == b)
    return correct / len(y_true)


def confusion_matrix(
    y_true: Sequence[Any],
    y_pred: Sequence[Any],
    *,
    labels: Sequence[Any] | None = None,
) -> list[list[int]]:
    """Count matrix; ``matrix[i][j]`` = true ``labels[i]`` predicted as
    ``labels[j]``.  Default label order is first appearance in the data."""
    _check_pair(y_true, y_pred)
    label_list = list(labels) if labels is not None else _labels(y_true, y_pred)
    index = {label: i for i, label in enumerate(label_list)}
    matrix = [[0] * len(label_list) for _ in label_list]
    for actual, predicted in zip(y_true, y_pred, strict=True):
        if actual in index and predicted in index:
            matrix[index[actual]][index[predicted]] += 1
    return matrix


def _per_class(
    y_true: Sequence[Any], y_pred: Sequence[Any]
) -> dict[Any, tuple[float, float, float, int]]:
    """label -> (precision, recall, f1, support); 0.0 on zero division."""
    labels = _labels(y_true, y_pred)
    matrix = confusion_matrix(y_true, y_pred, labels=labels)
    result = {}
    for i, label in enumerate(labels):
        tp = matrix[i][i]
        fp = sum(matrix[row][i] for row in range(len(labels))) - tp
        fn = sum(matrix[i]) - tp
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        result[label] = (precision, recall, f1, sum(matrix[i]))
    return result


def _averaged(
    y_true: Sequence[Any],
    y_pred: Sequence[Any],
    *,
    average: str,
    pos_label: Any,
    column: int,
) -> float:
    _check_pair(y_true, y_pred)
    per_class = _per_class(y_true, y_pred)
    if average == "binary":
        if pos_label not in per_class:
            return 0.0
        return per_class[pos_label][column]
    if average == "macro":
        return sum(v[column] for v in per_class.values()) / len(per_class)
    if average == "weighted":
        total = sum(v[3] for v in per_class.values())
        return sum(v[column] * v[3] for v in per_class.values()) / total
    if average == "micro":
        # For single-label problems micro P = micro R = micro F1 = accuracy.
        return accuracy_score(y_true, y_pred)
    raise ValueError("average must be 'binary', 'macro', 'micro' or 'weighted'")


def precision_score(
    y_true: Sequence[Any],
    y_pred: Sequence[Any],
    *,
    average: str = "binary",
    pos_label: Any = 1,
) -> float:
    return _averaged(y_true, y_pred, average=average, pos_label=pos_label, column=0)


def recall_score(
    y_true: Sequence[Any],
    y_pred: Sequence[Any],
    *,
    average: str = "binary",
    pos_label: Any = 1,
) -> float:
    return _averaged(y_true, y_pred, average=average, pos_label=pos_label, column=1)


def f1_score(
    y_true: Sequence[Any],
    y_pred: Sequence[Any],
    *,
    average: str = "binary",
    pos_label: Any = 1,
) -> float:
    return _averaged(y_true, y_pred, average=average, pos_label=pos_label, column=2)


def classification_report(y_true: Sequence[Any], y_pred: Sequence[Any]) -> dict[Any, Any]:
    """Per-label precision/recall/f1/support plus ``accuracy`` and the
    ``macro avg`` / ``weighted avg`` rows, as plain dicts."""
    _check_pair(y_true, y_pred)
    report: dict[Any, Any] = {}
    for label, (precision, recall, f1, support) in _per_class(y_true, y_pred).items():
        report[label] = {
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "support": float(support),
        }
    report["accuracy"] = accuracy_score(y_true, y_pred)  # type: ignore[assignment]
    for name, average in (("macro avg", "macro"), ("weighted avg", "weighted")):
        report[name] = {
            "precision": precision_score(y_true, y_pred, average=average),
            "recall": recall_score(y_true, y_pred, average=average),
            "f1": f1_score(y_true, y_pred, average=average),
            "support": float(len(y_true)),
        }
    return report


def mean_absolute_error(y_true: Sequence[float], y_pred: Sequence[float]) -> float:
    _check_pair(y_true, y_pred)
    return sum(abs(a - b) for a, b in zip(y_true, y_pred, strict=True)) / len(y_true)


def mean_squared_error(y_true: Sequence[float], y_pred: Sequence[float]) -> float:
    _check_pair(y_true, y_pred)
    return sum((a - b) ** 2 for a, b in zip(y_true, y_pred, strict=True)) / len(y_true)


def root_mean_squared_error(y_true: Sequence[float], y_pred: Sequence[float]) -> float:
    return math.sqrt(mean_squared_error(y_true, y_pred))


def r2_score(y_true: Sequence[float], y_pred: Sequence[float]) -> float:
    """Coefficient of determination; 1.0 is perfect, 0.0 is as good as
    always predicting the mean, negative is worse.  Constant ``y_true``
    scores 1.0 when predicted exactly, else 0.0."""
    _check_pair(y_true, y_pred)
    mean = sum(y_true) / len(y_true)
    ss_tot = sum((a - mean) ** 2 for a in y_true)
    ss_res = sum((a - b) ** 2 for a, b in zip(y_true, y_pred, strict=True))
    if ss_tot == 0:
        return 1.0 if ss_res == 0 else 0.0
    return 1.0 - ss_res / ss_tot


def train_test_split(
    X: Sequence[Any],
    y: Sequence[Any] | None = None,
    *,
    test_size: float | int = 0.25,  # float = fraction, int = count
    seed: int | None = 0,
    shuffle: bool = True,
    stratify: bool = False,
) -> tuple[list[Any], ...]:
    """Split into train/test parts with a seeded shuffle.

    ``test_size`` is a fraction in (0, 1) or an absolute count.  Returns
    ``(X_train, X_test)``, or ``(X_train, X_test, y_train, y_test)`` when
    ``y`` is given.  ``stratify=True`` (needs ``y``) keeps each class's
    proportion in both parts as closely as integer counts allow; classes
    with a single sample stay entirely in the training part.
    """
    n = len(X)
    if n < 2:
        raise ValueError("need at least 2 samples to split")
    if y is not None and len(y) != n:
        raise ValueError(f"X has {n} samples but y has {len(y)} labels")
    if isinstance(test_size, float):
        if not 0.0 < test_size < 1.0:
            raise ValueError("float test_size must be in (0, 1)")
        n_test = max(1, round(n * test_size))
    else:
        n_test = int(test_size)
    if not 1 <= n_test < n:
        raise ValueError(f"test_size leaves {n_test} test samples out of {n}")
    if stratify and y is None:
        raise ValueError("stratify=True requires y")

    rng = random.Random(seed)
    indices = list(range(n))
    if stratify:
        assert y is not None  # checked above
        by_label: dict[Any, list[int]] = {}
        for i, label in enumerate(y):
            by_label.setdefault(label, []).append(i)
        test_indices: list[int] = []
        for members in by_label.values():
            group = members[:]
            if shuffle:
                rng.shuffle(group)
            if len(group) == 1:
                continue  # lone sample stays in train
            take = round(len(group) * n_test / n)
            take = min(max(take, 1), len(group) - 1)
            test_indices.extend(group[:take])
        test_set = set(test_indices)
        train_indices = [i for i in indices if i not in test_set]
        if shuffle:
            rng.shuffle(train_indices)
            rng.shuffle(test_indices)
    else:
        if shuffle:
            rng.shuffle(indices)
        test_indices = indices[:n_test]
        train_indices = indices[n_test:]

    x_train = [X[i] for i in train_indices]
    x_test = [X[i] for i in test_indices]
    if y is None:
        return x_train, x_test
    return (
        x_train,
        x_test,
        [y[i] for i in train_indices],
        [y[i] for i in test_indices],
    )
