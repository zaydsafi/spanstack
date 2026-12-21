# Analytics (`spanstack-analytics`)

Status: **TESTED** (0.17.0-alpha). Package README is the source; mirrored here.

Privacy-aware product/web analytics for Spanstack. Stdlib-only, no network,
no cookies set by this package.

```python
from spanstack_analytics import Analytics, PrivacyConfig, SQLiteStore

analytics = Analytics(SQLiteStore("analytics.db"))
analytics.track_pageview(
    "/pricing",
    visitor_id="u-123",
    ip="203.0.113.87",
    referrer="https://news.example/article",
    url="https://shop.example/pricing?utm_source=newsletter&utm_medium=email",
)
analytics.track("signup", visitor_id="u-123", properties={"plan": "pro"})

board = analytics.dashboard()  # counts, top pages/referrers/events/sources
analytics.timeseries(bucket="day")  # zero-filled UTC buckets
analytics.funnel(["pageview", "signup"])
analytics.retention(period="week")  # cohorts by first-seen week
analytics.sessions()  # 30-minute inactivity timeout
```

Cookieless mode (no client identifier at all):

```python
analytics = Analytics(privacy=PrivacyConfig(cookieless=True, salt="server-secret"))
analytics.track_pageview(
    "/", ip="203.0.113.87", user_agent="Mozilla/5.0 ...", dnt=request.headers.get("DNT")
)
```

- **Events**: pageviews + custom events with JSON properties, path, referrer
  and UTM parameters (`parse_utm` handles full URLs and bare query strings).
- **Sessions**: timeout-based (default 30 min). `sessionize()` recomputes
  from stored events; live tracking assigns session ids incrementally.
- **Funnels**: ordered steps per visitor; steps can be path-restricted
  (`FunnelStep("pageview", path="/pricing")`).
- **Retention**: cohorts by first-seen day/week(Monday)/month, activity in
  each later period. First-seen means first seen in the data you pass in.
- **Privacy**: IPs anonymized by default (IPv4 /24, IPv6 /48), `DNT: 1`
  respected by default (tracking returns `None`, nothing stored), optional
  cookieless mode deriving a daily-rotating salted hash of IP + user agent —
  raw IP/UA are never stored in that mode. The salt must stay secret.
- **Stores**: `InMemoryStore` and `SQLiteStore` behind the `EventStore`
  protocol. Analysis helpers are pure functions over event lists, so any
  store works; narrow the time range for very large datasets.
- Timestamps are UTC (naive input is assumed UTC). Aggregation is in-memory;
  there is no bot filtering, geo lookup, or real-time streaming.
