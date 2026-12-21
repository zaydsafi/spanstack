# spanstack-ml

Classical machine learning for Spanstack. Pure Python, stdlib-only —
no numpy, no scikit-learn, no neural networks.

```python
from spanstack_ml import (
    TfidfVectorizer, NaiveBayesTextClassifier, SentimentScorer,
    KNeighborsClassifier, LinearRegression, ItemItemRecommender,
    train_test_split, accuracy_score, f1_score, confusion_matrix,
)

vectorizer = TfidfVectorizer()
matrix = vectorizer.fit_transform(["the cat sat", "the dog ran"])
vectorizer.get_feature_names_out()        # ['cat', 'dog', 'ran', 'sat', 'the']

clf = NaiveBayesTextClassifier().fit(
    ["great film", "awful film"], ["pos", "neg"])
clf.predict(["great story"])              # ['pos']
clf.predict_proba(["great story"])        # rows sum to 1.0

SentimentScorer().score("not bad")                       # positive
SentimentScorer(lang="fa").score("این فیلم خیلی خوب است")  # positive
SentimentScorer(lang="ps").score("دا ډېر ښه دی")            # positive
SentimentScorer(lang="es").score("es muy buena")          # positive
SentimentScorer(lang="fr").score("ce film est très bon")  # positive
SentimentScorer(lang="de").score("dieser Film ist sehr gut")  # positive
SentimentScorer(lang="ar").score("هذا الفيلم جيد جدا")     # positive

knn = KNeighborsClassifier(k=3).fit(X_train, y_train)
reg = LinearRegression().fit(X, y)        # or method="gradient"
reg.coef_, reg.intercept_, reg.score(X, y)  # R^2

rec = ItemItemRecommender().fit({"ada": {"dune": 5, "emma": 1}, ...})
rec.similar_items("dune"); rec.recommend("ada", k=5)

X_train, X_test, y_train, y_test = train_test_split(X, y, seed=42, stratify=True)
accuracy_score(y_test, clf.predict(X_test))
```

- **Text**: `tokenize` (Unicode, contractions kept), `CountVectorizer`
  (optional binary), `TfidfVectorizer` (smoothed idf
  `ln((1+n)/(1+df))+1`, optional sublinear tf, L2 rows). Both support
  `min_df` (count or fraction), `max_features`, `stop_words`.
  `MultinomialNB(alpha=1.0)` over count matrices + the
  `NaiveBayesTextClassifier` raw-text pipeline.
- **Sentiment**: small hand-written lexicons for English (`en`),
  Dari/Persian (`fa`), Pashto (`ps`), Spanish (`es`), French (`fr`),
  German (`de`) and Arabic (`ar`), merged under `lang="auto"`. The
  es/fr/de/ar lexicons are starter drafts (60–85 entries each including
  gender/inflection variants), not reviewed corpora. Negation flips a
  sentiment word within a 3-token window (no es bueno, pas bon,
  nicht gut, ليس جيدا; fa/ps postposed negation like خوب نیست / ښه نه دی
  included); intensifiers (very / خیلی / muy / très / sehr) scale by
  1.5, as does postposed Arabic جدا (جيد جدا). Latin acute/grave accents
  fold (fantastico == fantástico) but ñ/umlauts/ç stay distinct
  (schön != schon); French elisions split (l'excellent, n'aime).
  Score is VADER-style normalized to (-1, 1) with
  positive/negative/neutral labels and per-word `hits`.
- **Models**: `KNeighborsClassifier`/`KNeighborsRegressor`
  (euclidean/manhattan/cosine, uniform or distance weights),
  `LinearRegression` by normal equations (exact; `ridge=` for collinear
  data) or batch gradient descent on standardized features.
- **Recommendations**: item-item adjusted-cosine collaborative filtering
  over a `{user: {item: rating}}` mapping or `(user, item, rating)`
  triples; unknown users get a popularity fallback.
- **Metrics/split**: accuracy, precision/recall/F1
  (binary/macro/micro/weighted), confusion matrix, classification
  report, MAE/MSE/RMSE/R², and a seeded (optionally stratified)
  `train_test_split`.

Limits: dense `list[list[float]]` matrices and O(n) kNN scans — built
for small/medium data, teaching and app features, not large-scale
training. No sparse matrices, no feature scaling helpers (scale inputs
yourself for kNN/gradient descent), no persistence format, no
cross-validation/grid search, no deep learning. The sentiment lexicons
are a few dozen words per language (es/fr/de/ar are unreviewed starter
drafts): no sarcasm, slang, dialect or domain terms, morphology only
where variants are listed (no Arabic ال- stripping, few verb forms),
`lang="auto"` can hit cross-language false friends (es/fr `mal`), and
negation is a fixed window, not syntax.
