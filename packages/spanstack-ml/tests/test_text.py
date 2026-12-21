# spanstack-ml: tokenize, count/TF-IDF vectorizers, naive Bayes.
import math

import pytest
from spanstack_ml import (
    CountVectorizer,
    MultinomialNB,
    NaiveBayesTextClassifier,
    NotFittedError,
    TfidfVectorizer,
    tokenize,
)


def test_tokenize_unicode_and_contractions():
    assert tokenize("Don't stop, BELIEVING!") == ["don't", "stop", "believing"]
    assert tokenize("سلام دنیا 123") == ["سلام", "دنیا", "123"]
    assert tokenize("snake_case") == ["snake", "case"]


def test_count_vectorizer_counts_and_binary():
    vec = CountVectorizer().fit(["cat dog cat", "dog bird"])
    assert vec.get_feature_names_out() == ["bird", "cat", "dog"]
    assert vec.transform(["cat cat fish"]) == [[0.0, 2.0, 0.0]]
    binary = CountVectorizer(binary=True).fit(["cat dog cat"])
    assert binary.transform(["cat cat"]) == [[1.0, 0.0]]


def test_vectorizer_min_df_max_features_stop_words():
    docs = ["the cat sat", "the dog sat", "the bird"]
    vec = TfidfVectorizer(stop_words=["the"], min_df=2).fit(docs)
    assert vec.get_feature_names_out() == ["sat"]
    capped = CountVectorizer(max_features=2).fit(docs)
    # df: the=3, sat=2, then bird/cat/dog tie at 1 -> alphabetical cap.
    assert capped.get_feature_names_out() == ["sat", "the"]


def test_tfidf_hand_computed_values():
    # n=2; df: bird=1, cat=2, dog=1.
    # idf = ln((1+n)/(1+df)) + 1  ->  cat: ln(3/3)+1 = 1, others ln(3/2)+1.
    vec = TfidfVectorizer(norm=None).fit(["cat dog", "cat cat bird"])
    rare = math.log(1.5) + 1.0
    assert vec.get_feature_names_out() == ["bird", "cat", "dog"]
    assert vec.idf_ == pytest.approx([rare, 1.0, rare])
    rows = vec.transform(["cat dog", "cat cat bird"])
    assert rows[0] == pytest.approx([0.0, 1.0, rare])
    assert rows[1] == pytest.approx([rare, 2.0, 0.0])


def test_tfidf_l2_normalization_and_sublinear():
    rows = TfidfVectorizer().fit_transform(["cat dog", "cat cat bird"])
    for row in rows:
        assert sum(v * v for v in row) == pytest.approx(1.0)
    sub = TfidfVectorizer(norm=None, sublinear_tf=True).fit(["cat cat cat"])
    # Single doc: idf(cat) = ln(2/2)+1 = 1; tf = 1 + ln(3).
    assert sub.transform(["cat cat cat"]) == [[pytest.approx(1.0 + math.log(3))]]


def test_vectorizer_unfitted_and_empty():
    with pytest.raises(NotFittedError):
        TfidfVectorizer().transform(["x"])
    with pytest.raises(ValueError):
        CountVectorizer().fit([])
    with pytest.raises(ValueError):
        CountVectorizer(min_df=5).fit(["only once"])


def test_multinomial_nb_hand_computed_probabilities():
    # alpha=1, 2 features: class a counts [2,0] -> P = [3/4, 1/4];
    # class b counts [0,2] -> P = [1/4, 3/4]; priors 1/2 each.
    model = MultinomialNB(alpha=1.0).fit([[2, 0], [0, 2]], ["a", "b"])
    assert model.classes_ == ["a", "b"]
    assert model.feature_log_prob_[0] == pytest.approx([math.log(0.75), math.log(0.25)])
    # [1,0]: posterior a = .5*.75 / (.5*.75 + .5*.25) = 0.75.
    assert model.predict_proba([[1, 0]])[0] == pytest.approx([0.75, 0.25])
    # [3,1]: a ~ .75^3*.25, b ~ .25^3*.75 -> ratio 9:1.
    assert model.predict_proba([[3, 1]])[0] == pytest.approx([0.9, 0.1])
    assert model.predict([[0, 5], [5, 0]]) == ["b", "a"]


def test_multinomial_nb_validation():
    with pytest.raises(ValueError):
        MultinomialNB(alpha=0)
    with pytest.raises(ValueError):
        MultinomialNB().fit([[1, -1]], ["a"])
    model = MultinomialNB().fit([[1, 0]], ["a"])
    with pytest.raises(ValueError):
        model.predict([[1, 0, 0]])


def test_naive_bayes_text_classifier():
    texts = [
        "great wonderful film",
        "excellent lovely story",
        "awful terrible film",
        "horrible boring story",
    ]
    labels = ["pos", "pos", "neg", "neg"]
    clf = NaiveBayesTextClassifier().fit(texts, labels)
    assert clf.predict(["wonderful great", "terrible awful"]) == ["pos", "neg"]
    proba = clf.predict_proba(["great film"])[0]
    assert sum(proba) == pytest.approx(1.0)
    assert proba[clf.classes_.index("pos")] > 0.5
