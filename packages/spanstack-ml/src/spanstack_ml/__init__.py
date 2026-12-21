"""Spanstack ML: classical machine learning in pure Python.

TF-IDF / count vectorizers, multinomial naive Bayes text classification,
en/fa/ps/es/fr/de/ar lexicon sentiment (es/fr/de/ar are small starter
drafts), kNN classification/regression, linear
regression (normal equations or gradient descent), item-item cosine
recommendations, a seeded train/test split and metrics.  Stdlib only,
dense ``list[list[float]]`` matrices -- see the README for honest limits.
"""

from spanstack_ml.metrics import (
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
    train_test_split,
)
from spanstack_ml.models import (
    KNeighborsClassifier,
    KNeighborsRegressor,
    LinearRegression,
    cosine_similarity,
    euclidean_distance,
    manhattan_distance,
)
from spanstack_ml.recommend import ItemItemRecommender, Recommender
from spanstack_ml.sentiment import (
    LEXICONS,
    NEGATORS,
    SentimentResult,
    SentimentScorer,
    sentiment_score,
)
from spanstack_ml.text import (
    CountVectorizer,
    MultinomialNB,
    NaiveBayesTextClassifier,
    NotFittedError,
    TfidfVectorizer,
    tokenize,
)

__version__ = "0.23.0-alpha"

__all__ = [
    "LEXICONS",
    "NEGATORS",
    "CountVectorizer",
    "ItemItemRecommender",
    "KNeighborsClassifier",
    "KNeighborsRegressor",
    "LinearRegression",
    "MultinomialNB",
    "NaiveBayesTextClassifier",
    "NotFittedError",
    "Recommender",
    "SentimentResult",
    "SentimentScorer",
    "TfidfVectorizer",
    "__version__",
    "accuracy_score",
    "classification_report",
    "confusion_matrix",
    "cosine_similarity",
    "euclidean_distance",
    "f1_score",
    "manhattan_distance",
    "mean_absolute_error",
    "mean_squared_error",
    "precision_score",
    "r2_score",
    "recall_score",
    "root_mean_squared_error",
    "sentiment_score",
    "tokenize",
    "train_test_split",
]
