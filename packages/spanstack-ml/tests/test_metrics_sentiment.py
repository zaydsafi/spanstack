# spanstack-ml: metrics, train/test split, sentiment lexicons.
import math

import pytest
from spanstack_ml import (
    LEXICONS,
    SentimentScorer,
    accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
    mean_absolute_error,
    mean_squared_error,
    precision_score,
    r2_score,
    recall_score,
    root_mean_squared_error,
    sentiment_score,
    train_test_split,
)

# TP=2, FP=1, FN=1, TN=2 (labels sorted by first appearance: 1 then 0).
Y_TRUE = [1, 1, 0, 0, 1, 0]
Y_PRED = [1, 0, 0, 0, 1, 1]


def test_confusion_matrix_and_accuracy():
    assert confusion_matrix(Y_TRUE, Y_PRED) == [[2, 1], [1, 2]]
    assert confusion_matrix(Y_TRUE, Y_PRED, labels=[0, 1]) == [[2, 1], [1, 2]]
    assert accuracy_score(Y_TRUE, Y_PRED) == pytest.approx(4 / 6)


def test_precision_recall_f1_binary_and_macro():
    assert precision_score(Y_TRUE, Y_PRED) == pytest.approx(2 / 3)
    assert recall_score(Y_TRUE, Y_PRED) == pytest.approx(2 / 3)
    assert f1_score(Y_TRUE, Y_PRED) == pytest.approx(2 / 3)
    assert f1_score(Y_TRUE, Y_PRED, average="macro") == pytest.approx(2 / 3)
    assert f1_score(Y_TRUE, Y_PRED, average="micro") == pytest.approx(4 / 6)
    # Perfect and empty-prediction edge cases.
    assert precision_score([1, 0], [1, 0]) == 1.0
    assert precision_score([1, 0], [0, 0]) == 0.0  # zero division -> 0


def test_classification_report_shape():
    report = classification_report(Y_TRUE, Y_PRED)
    assert report[1]["support"] == 3.0
    assert report["accuracy"] == pytest.approx(4 / 6)
    assert report["macro avg"]["f1"] == pytest.approx(2 / 3)


def test_regression_metrics_hand_values():
    y_true, y_pred = [1, 2, 3], [1, 2, 5]  # errors 0, 0, -2
    assert mean_absolute_error(y_true, y_pred) == pytest.approx(2 / 3)
    assert mean_squared_error(y_true, y_pred) == pytest.approx(4 / 3)
    assert root_mean_squared_error(y_true, y_pred) == pytest.approx(math.sqrt(4 / 3))
    assert r2_score(y_true, y_true) == 1.0
    assert r2_score(y_true, [2, 2, 2]) == pytest.approx(0.0)  # mean predictor
    assert r2_score([5, 5], [5, 5]) == 1.0  # constant target, exact


def test_metrics_length_validation():
    with pytest.raises(ValueError):
        accuracy_score([1], [1, 0])
    with pytest.raises(ValueError):
        mean_absolute_error([], [])


def test_train_test_split_seeded_deterministic():
    first = train_test_split(list(range(10)), test_size=0.3, seed=42)
    second = train_test_split(list(range(10)), test_size=0.3, seed=42)
    assert first == second
    x_train, x_test = first
    assert len(x_train) == 7 and len(x_test) == 3
    assert sorted(x_train + x_test) == list(range(10))
    other = train_test_split(list(range(10)), test_size=0.3, seed=7)
    assert other != first


def test_train_test_split_with_y_and_count_size():
    X = [[i] for i in range(8)]
    y = list("aabbccdd")
    x_train, x_test, y_train, y_test = train_test_split(X, y, test_size=2, seed=0)
    assert len(x_test) == len(y_test) == 2
    assert len(x_train) == len(y_train) == 6
    for row, label in zip(x_test, y_test, strict=True):
        assert y[row[0]] == label  # X/y stay aligned


def test_train_test_split_stratified():
    X = list(range(20))
    y = ["a"] * 10 + ["b"] * 10
    _, _, y_train, y_test = train_test_split(X, y, test_size=0.2, seed=1, stratify=True)
    assert sorted(y_test) == ["a", "a", "b", "b"]
    assert y_train.count("a") == y_train.count("b") == 8
    with pytest.raises(ValueError):
        train_test_split(X, test_size=0.2, stratify=True)


def test_sentiment_english_and_negation():
    scorer = SentimentScorer()
    assert scorer.score("a good film").label == "positive"
    assert scorer.score("not good").label == "negative"
    assert scorer.score("not bad at all").label == "positive"
    assert scorer.score("the cat sat").label == "neutral"
    # "good" raw=1 -> 1/sqrt(1+15) = 0.25 exactly.
    assert scorer.score("good").score == pytest.approx(0.25)
    assert scorer.score("very good").raw == pytest.approx(1.5)
    assert scorer.score("terrible").score < scorer.score("bad").score < 0


def test_sentiment_dari():
    scorer = SentimentScorer(lang="fa")
    assert scorer.score("این فیلم خیلی خوب است").label == "positive"
    assert scorer.score("این فیلم بد است").label == "negative"
    assert scorer.score("خوب نیست").label == "negative"  # postposed negation
    assert scorer.score("بد نیست").label == "positive"


def test_sentiment_pashto():
    scorer = SentimentScorer(lang="ps")
    assert scorer.score("دا ډېر ښه دی").label == "positive"
    assert scorer.score("دا خراب دی").label == "negative"
    assert scorer.score("ښه نه دی").label == "negative"
    assert scorer.score("مننه، ډېره مهرباني").label == "positive"


def test_sentiment_auto_merges_and_lang_restricts():
    assert sentiment_score("good خوب ښه").raw == pytest.approx(3.0)
    assert SentimentScorer(lang="fa").score("good").label == "neutral"
    with pytest.raises(ValueError):
        SentimentScorer(lang="de")
    for lang in ("en", "fa", "ps"):
        assert len(LEXICONS[lang]) >= 40
