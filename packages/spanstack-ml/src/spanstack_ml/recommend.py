"""Item-item collaborative filtering with adjusted cosine similarity.

    recommender = ItemItemRecommender().fit({
        "ada":  {"dune": 5, "hobbit": 4, "emma": 1},
        "bibi": {"dune": 5, "hobbit": 5, "emma": 2},
        "cy":   {"emma": 5, "persuasion": 5},
    })
    recommender.similar_items("dune")        # [("hobbit", 0.98...), ...]
    recommender.recommend("ada", k=2)        # [(item, predicted_rating)]

Ratings may also be ``(user, item, rating)`` triples.  Similarity is the
adjusted cosine: each user's ratings are mean-centered before item
vectors are compared, which removes "generous vs strict rater" bias.
Missing ratings count as 0 after centering.  Unknown users get the
popularity fallback (highest mean rating, then most ratings) -- there is
no content-based cold-start model here.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from spanstack_ml.models import cosine_similarity
from spanstack_ml.text import NotFittedError

__all__ = ["ItemItemRecommender", "Recommender"]


class ItemItemRecommender:
    """Recommend items similar to the ones a user already rated highly."""

    def __init__(self, *, min_similarity: float = 0.0) -> None:
        self.min_similarity = min_similarity
        self._ratings: dict[Any, dict[Any, float]] = {}
        self._user_mean: dict[Any, float] = {}
        self._item_vectors: dict[Any, dict[Any, float]] = {}
        self._similarity_cache: dict[tuple[Any, Any], float] = {}

    # -- fitting ---------------------------------------------------------
    def fit(
        self,
        ratings: Mapping[Any, Mapping[Any, float]] | Iterable[tuple[Any, Any, float]],
    ) -> ItemItemRecommender:
        collected: dict[Any, dict[Any, float]] = {}
        if isinstance(ratings, Mapping):
            for user, items in ratings.items():
                collected[user] = {item: float(r) for item, r in items.items()}
        else:
            for user, item, rating in ratings:
                collected.setdefault(user, {})[item] = float(rating)
        collected = {u: items for u, items in collected.items() if items}
        if not collected:
            raise ValueError("cannot fit a recommender on zero ratings")
        self._ratings = collected
        self._user_mean = {
            user: sum(items.values()) / len(items) for user, items in collected.items()
        }
        # Centered item vectors: item -> {user: rating - user_mean}.
        vectors: dict[Any, dict[Any, float]] = {}
        for user, items in collected.items():
            for item, rating in items.items():
                vectors.setdefault(item, {})[user] = rating - self._user_mean[user]
        self._item_vectors = vectors
        self._similarity_cache = {}
        return self

    # -- introspection -----------------------------------------------------
    @property
    def users(self) -> list[Any]:
        return list(self._ratings)

    @property
    def items(self) -> list[Any]:
        return list(self._item_vectors)

    def _check_fitted(self) -> None:
        if not self._ratings:
            raise NotFittedError("ItemItemRecommender is not fitted yet")

    # -- similarity ----------------------------------------------------------
    def similarity(self, item_a: Any, item_b: Any) -> float:
        """Adjusted cosine similarity in [-1, 1] (0.0 for unknown items)."""
        self._check_fitted()
        if item_a == item_b:
            return 1.0 if item_a in self._item_vectors else 0.0
        key = (item_a, item_b)
        if key not in self._similarity_cache:
            vec_a = self._item_vectors.get(item_a, {})
            vec_b = self._item_vectors.get(item_b, {})
            users = sorted(set(vec_a) | set(vec_b), key=str)
            value = cosine_similarity(
                [vec_a.get(u, 0.0) for u in users],
                [vec_b.get(u, 0.0) for u in users],
            )
            self._similarity_cache[key] = value
            self._similarity_cache[(item_b, item_a)] = value
        return self._similarity_cache[key]

    def similar_items(self, item: Any, k: int = 5) -> list[tuple[Any, float]]:
        """The ``k`` most similar other items, best first."""
        self._check_fitted()
        scored = [
            (other, self.similarity(item, other)) for other in self._item_vectors if other != item
        ]
        scored = [pair for pair in scored if pair[1] > self.min_similarity]
        scored.sort(key=lambda pair: (-pair[1], str(pair[0])))
        return scored[:k]

    # -- recommendation ------------------------------------------------------
    def predict_rating(self, user: Any, item: Any) -> float:
        """Predicted rating: user mean plus similarity-weighted deviations
        of the user's rated items.  Unknown user/item falls back to the
        item mean / user mean / global mean, in that order."""
        self._check_fitted()
        if user not in self._ratings:
            return self._item_mean(item)
        if item not in self._item_vectors:
            return self._user_mean[user]
        numerator = denominator = 0.0
        for rated, rating in self._ratings[user].items():
            if rated == item:
                continue
            sim = self.similarity(item, rated)
            if sim <= self.min_similarity:
                continue
            numerator += sim * (rating - self._user_mean[user])
            denominator += abs(sim)
        if denominator == 0:
            return self._item_mean(item)
        return self._user_mean[user] + numerator / denominator

    def recommend(
        self, user: Any, k: int = 5, *, exclude_seen: bool = True
    ) -> list[tuple[Any, float]]:
        """Top-``k`` ``(item, predicted_rating)`` pairs for ``user``."""
        self._check_fitted()
        if user not in self._ratings:
            return self.popular_items(k)
        seen = set(self._ratings[user]) if exclude_seen else set()
        scored = [
            (item, self.predict_rating(user, item))
            for item in self._item_vectors
            if item not in seen
        ]
        scored.sort(key=lambda pair: (-pair[1], str(pair[0])))
        return scored[:k]

    def popular_items(self, k: int = 5) -> list[tuple[Any, float]]:
        """Items by mean rating (ties: more ratings first).  Cold start."""
        self._check_fitted()
        stats = []
        for item in self._item_vectors:
            ratings = [items[item] for items in self._ratings.values() if item in items]
            stats.append((item, sum(ratings) / len(ratings), len(ratings)))
        stats.sort(key=lambda entry: (-entry[1], -entry[2], str(entry[0])))
        return [(item, mean) for item, mean, _ in stats[:k]]

    def _item_mean(self, item: Any) -> float:
        ratings = [items[item] for items in self._ratings.values() if item in items]
        if ratings:
            return sum(ratings) / len(ratings)
        all_ratings = [r for items in self._ratings.values() for r in items.values()]
        return sum(all_ratings) / len(all_ratings) if all_ratings else 0.0


# Short alias.
Recommender = ItemItemRecommender
