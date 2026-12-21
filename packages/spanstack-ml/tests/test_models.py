# spanstack-ml: kNN, linear regression, recommender.
import pytest
from spanstack_ml import (
    ItemItemRecommender,
    KNeighborsClassifier,
    KNeighborsRegressor,
    LinearRegression,
    NotFittedError,
    cosine_similarity,
)


def test_knn_classifier_and_proba():
    clf = KNeighborsClassifier(k=3).fit([[0, 0], [0, 1], [5, 5], [5, 6]], ["a", "a", "b", "b"])
    assert clf.predict([[0, 0.2], [6, 5]]) == ["a", "b"]
    proba = clf.predict_proba([[0, 0.2]])[0]
    assert sum(proba) == pytest.approx(1.0)
    assert proba[clf.classes_.index("a")] == pytest.approx(2 / 3)


def test_knn_distance_weights_and_metrics():
    X, y = [[0.0], [2.0], [3.0]], ["near", "far", "far"]
    uniform = KNeighborsClassifier(k=3).fit(X, y)
    weighted = KNeighborsClassifier(k=3, weights="distance").fit(X, y)
    assert uniform.predict([[0.1]]) == ["far"]  # 2 votes vs 1
    assert weighted.predict([[0.1]]) == ["near"]  # 1/0.1 dominates
    manhattan = KNeighborsClassifier(k=1, metric="manhattan").fit([[0, 0], [3, 3]], ["a", "b"])
    assert manhattan.predict([[1, 1]]) == ["a"]
    distances, indices = manhattan.kneighbors([1, 1])
    assert distances == [2.0] and indices == [0]


def test_knn_regressor_hand_values():
    reg = KNeighborsRegressor(k=2).fit([[0], [2], [4]], [0.0, 2.0, 4.0])
    assert reg.predict([[1]]) == [pytest.approx(1.0)]  # mean(0, 2)
    weighted = KNeighborsRegressor(k=2, weights="distance").fit([[0], [4]], [0.0, 4.0])
    # weights 1/1 and 1/3 -> (0 + 4/3) / (4/3) = 1.
    assert weighted.predict([[1]]) == [pytest.approx(1.0)]


def test_knn_validation():
    with pytest.raises(ValueError):
        KNeighborsClassifier(k=0)
    with pytest.raises(ValueError):
        KNeighborsClassifier(k=5).fit([[0], [1]], ["a", "b"])
    with pytest.raises(NotFittedError):
        KNeighborsClassifier().predict([[0]])


def test_cosine_similarity_known_values():
    assert cosine_similarity([1, 0], [0, 1]) == pytest.approx(0.0)
    assert cosine_similarity([1, 1], [1, 1]) == pytest.approx(1.0)
    assert cosine_similarity([1, 0], [1, 1]) == pytest.approx(2**-0.5)
    assert cosine_similarity([0, 0], [1, 1]) == 0.0


def test_linear_regression_normal_equations_exact():
    reg = LinearRegression().fit([[0], [1], [2], [3]], [1, 3, 5, 7])  # y=2x+1
    assert reg.coef_ == pytest.approx([2.0])
    assert reg.intercept_ == pytest.approx(1.0)
    assert reg.predict([[4], [10]]) == pytest.approx([9.0, 21.0])
    assert reg.score([[0], [1], [2]], [1, 3, 5]) == pytest.approx(1.0)


def test_linear_regression_multivariate_and_no_intercept():
    # y = 2*x1 + x2 + 1
    reg = LinearRegression().fit([[1, 0], [0, 1], [1, 1], [2, 1]], [3, 2, 4, 6])
    assert reg.coef_ == pytest.approx([2.0, 1.0])
    assert reg.intercept_ == pytest.approx(1.0)
    through_origin = LinearRegression(fit_intercept=False).fit([[1], [2], [3]], [3, 6, 9])
    assert through_origin.coef_ == pytest.approx([3.0])
    assert through_origin.intercept_ == 0.0


def test_linear_regression_gradient_descent_converges():
    reg = LinearRegression(method="gradient", iterations=500).fit(
        [[0], [1], [2], [3]], [1, 3, 5, 7]
    )
    assert reg.coef_[0] == pytest.approx(2.0, abs=1e-3)
    assert reg.intercept_ == pytest.approx(1.0, abs=1e-3)
    assert reg.n_iter_ == 500


def test_linear_regression_singular_and_ridge():
    collinear = [[1, 2], [2, 4], [3, 6]]
    with pytest.raises(ValueError, match="singular"):
        LinearRegression().fit(collinear, [1, 2, 3])
    ridged = LinearRegression(ridge=1.0).fit(collinear, [1, 2, 3])
    assert len(ridged.predict([[1, 2]])) == 1


RATINGS = {
    "ada": {"dune": 5, "hobbit": 4, "emma": 1},
    "bibi": {"dune": 5, "hobbit": 5, "emma": 2},
    "cy": {"emma": 5, "persuasion": 5},
    "di": {"dune": 4, "hobbit": 4, "persuasion": 1},
}


def test_recommender_similarity_signs():
    rec = ItemItemRecommender().fit(RATINGS)
    assert rec.similarity("dune", "dune") == 1.0
    assert rec.similarity("dune", "hobbit") > 0.9
    assert rec.similarity("dune", "emma") < 0
    assert rec.similar_items("dune")[0][0] == "hobbit"


def test_recommender_recommend_excludes_seen():
    rec = ItemItemRecommender().fit(RATINGS)
    recommendations = rec.recommend("ada", k=5)
    assert [item for item, _ in recommendations] == ["persuasion"]
    assert rec.recommend("ada", k=5, exclude_seen=False)[0][0] in {
        "dune",
        "hobbit",
        "persuasion",
    }


def test_recommender_triples_and_cold_start():
    rec = ItemItemRecommender().fit([("ada", "dune", 5), ("ada", "emma", 1), ("bibi", "dune", 4)])
    assert set(rec.users) == {"ada", "bibi"}
    popular = rec.recommend("unknown-user", k=1)
    assert popular == [("dune", pytest.approx(4.5))]
    assert rec.predict_rating("unknown-user", "emma") == pytest.approx(1.0)
