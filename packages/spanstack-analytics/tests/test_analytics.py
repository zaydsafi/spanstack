# spanstack-analytics: events, privacy, sessions, funnels, cohorts, dashboard.
from datetime import UTC, datetime, timedelta

import pytest

from spanstack_analytics import (
    Analytics,
    Event,
    FunnelStep,
    InMemoryStore,
    InvalidEventError,
    PrivacyConfig,
    PrivacyError,
    SQLiteStore,
    anonymize_ip,
    cookieless_visitor_id,
    dashboard,
    funnel,
    parse_dnt,
    parse_utm,
    retention_cohorts,
    sessionize,
    timeseries,
)

T0 = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)  # a Monday


def ev(name, visitor, at, **kwargs):
    return Event(name=name, visitor_id=visitor, timestamp=at, **kwargs)


# -- events & UTM ----------------------------------------------------------


def test_event_validation_and_kind():
    assert ev("pageview", "u1", T0).is_pageview
    assert ev("signup", "u1", T0).kind == "custom"
    with pytest.raises(InvalidEventError):
        ev("", "u1", T0)
    with pytest.raises(InvalidEventError):
        ev("signup", "", T0)
    with pytest.raises(InvalidEventError):
        ev("signup", "u1", T0, properties={"bad": object()})


def test_event_naive_timestamp_assumed_utc_and_dict_roundtrip():
    event = ev("pageview", "u1", datetime(2026, 1, 5, 10, 0), path="/", properties={"a": 1})
    assert event.timestamp.tzinfo is UTC
    assert Event.from_dict(event.to_dict()) == event


def test_parse_utm_full_url_and_query():
    utm = parse_utm(
        "https://shop.example/p?utm_source=news%20letter&utm_medium=email"
        "&utm_campaign=jan&utm_term=shoes&utm_content=banner&utm_source=dup"
    )
    assert utm is not None
    assert (utm.source, utm.medium, utm.campaign) == ("news letter", "email", "jan")
    assert (utm.term, utm.content) == ("shoes", "banner")
    assert parse_utm("utm_source=google") is not None
    assert parse_utm("https://x.example/?page=2") is None
    assert parse_utm("") is None and parse_utm(None) is None


# -- privacy ---------------------------------------------------------------


def test_anonymize_ipv4():
    assert anonymize_ip("203.0.113.87") == "203.0.113.0"
    assert anonymize_ip("203.0.113.87", ipv4_keep_octets=2) == "203.0.0.0"
    assert anonymize_ip("203.0.113.87", ipv4_keep_octets=0) == "0.0.0.0"


def test_anonymize_ipv6_and_mapped():
    assert anonymize_ip("2001:db8:85a3:8d3:1319:8a2e:370:7348") == "2001:db8:85a3::"
    assert anonymize_ip("::ffff:203.0.113.87") == "203.0.113.0"
    with pytest.raises(PrivacyError):
        anonymize_ip("not-an-ip")
    with pytest.raises(PrivacyError):
        anonymize_ip("203.0.113.87", ipv4_keep_octets=5)


def test_parse_dnt():
    assert parse_dnt("1") and parse_dnt(" true ") and parse_dnt(True)
    assert not parse_dnt("0") and not parse_dnt(None) and not parse_dnt(False)


def test_cookieless_id_stable_within_window_rotates_after():
    day1 = cookieless_visitor_id("203.0.113.87", "UA", salt="s3cret", at=T0)
    later_same_day = cookieless_visitor_id(
        "203.0.113.87", "UA", salt="s3cret", at=T0 + timedelta(hours=5)
    )
    next_day = cookieless_visitor_id("203.0.113.87", "UA", salt="s3cret", at=T0 + timedelta(days=1))
    other_ua = cookieless_visitor_id("203.0.113.87", "Other", salt="s3cret", at=T0)
    assert day1 == later_same_day
    assert day1 != next_day and day1 != other_ua
    assert len(day1) == 32
    with pytest.raises(PrivacyError):
        cookieless_visitor_id("203.0.113.87", "UA", salt="", at=T0)
    with pytest.raises(PrivacyError):
        PrivacyConfig(cookieless=True)  # salt required


def test_tracker_respects_dnt_and_anonymizes_ip():
    analytics = Analytics()
    assert analytics.track_pageview("/", visitor_id="u1", dnt="1") is None
    assert analytics.store.count() == 0
    event = analytics.track_pageview("/", visitor_id="u1", ip="203.0.113.87", dnt="0")
    assert event is not None and event.ip == "203.0.113.0"
    ignoring = Analytics(privacy=PrivacyConfig(respect_dnt=False, anonymize_ips=False))
    kept = ignoring.track_pageview("/", visitor_id="u1", ip="203.0.113.87", dnt="1")
    assert kept is not None and kept.ip == "203.0.113.87"


def test_tracker_cookieless_mode_stores_no_raw_ip():
    analytics = Analytics(privacy=PrivacyConfig(cookieless=True, salt="s3cret"))
    event = analytics.track_pageview("/", ip="203.0.113.87", user_agent="UA", timestamp=T0)
    assert event is not None
    assert event.ip is None
    assert event.visitor_id == cookieless_visitor_id("203.0.113.87", "UA", salt="s3cret", at=T0)
    with pytest.raises(InvalidEventError):
        analytics.track_pageview("/")  # no ip/ua to derive from


def test_tracker_requires_visitor_and_extracts_url():
    analytics = Analytics()
    with pytest.raises(InvalidEventError):
        analytics.track_pageview("/")
    event = analytics.track(
        "pageview",
        visitor_id="u1",
        url="https://shop.example/pricing?utm_source=newsletter&utm_medium=email",
    )
    assert event is not None and event.path == "/pricing"
    assert event.utm is not None and event.utm.source == "newsletter"


# -- stores ----------------------------------------------------------------


@pytest.mark.parametrize("make_store", [InMemoryStore, SQLiteStore])
def test_stores_query_filters_and_range(make_store):
    store = make_store()
    store.add_many(
        [
            ev("pageview", "u1", T0, path="/"),
            ev("signup", "u1", T0 + timedelta(hours=1)),
            ev("pageview", "u2", T0 + timedelta(hours=2), path="/pricing"),
        ]
    )
    assert store.count() == 3
    assert [e.name for e in store.query(name="pageview")] == ["pageview", "pageview"]
    assert len(store.query(visitor_id="u1")) == 2
    window = store.query(start=T0 + timedelta(minutes=30), end=T0 + timedelta(hours=2))
    assert [e.name for e in window] == ["signup"]  # [start, end)
    store.clear()
    assert store.count() == 0


def test_sqlite_store_persists_to_file(tmp_path):
    path = tmp_path / "analytics.db"
    with SQLiteStore(path) as store:
        store.add(
            ev(
                "pageview",
                "u1",
                T0,
                path="/",
                utm=parse_utm("utm_source=google&utm_medium=cpc"),
                properties={"plan": "pro"},
                ip="203.0.113.0",
            )
        )
    reopened = SQLiteStore(path)
    (event,) = reopened.query()
    assert event.path == "/" and event.properties == {"plan": "pro"}
    assert event.utm is not None and event.utm.source == "google"
    assert event.timestamp == T0 and event.ip == "203.0.113.0"
    reopened.close()


# -- sessions --------------------------------------------------------------


def test_sessionize_timeout_split_and_boundary():
    events = [
        ev("pageview", "u1", T0, path="/"),
        ev("pageview", "u1", T0 + timedelta(minutes=30), path="/a"),  # exactly timeout: same
        ev("pageview", "u1", T0 + timedelta(minutes=61), path="/b"),  # 31-min gap: new
        ev("pageview", "u2", T0 + timedelta(minutes=5), path="/"),
    ]
    sessions = sessionize(events)
    assert len(sessions) == 3
    first = next(s for s in sessions if s.visitor_id == "u1" and s.event_count == 2)
    assert first.entry_path == "/" and first.exit_path == "/a"
    assert first.duration_seconds == 1800 and not first.is_bounce
    assert sum(1 for s in sessions if s.is_bounce) == 2
    # Deterministic ids across runs.
    assert [s.session_id for s in sessionize(events)] == [s.session_id for s in sessions]


def test_tracker_assigns_sessions_by_timeout():
    analytics = Analytics(session_timeout=timedelta(minutes=30))
    first = analytics.track_pageview("/", visitor_id="u1", timestamp=T0)
    second = analytics.track_pageview("/a", visitor_id="u1", timestamp=T0 + timedelta(minutes=10))
    third = analytics.track_pageview("/b", visitor_id="u1", timestamp=T0 + timedelta(hours=2))
    assert first is not None and second is not None and third is not None
    assert first.session_id == second.session_id != third.session_id
    assert len(analytics.sessions()) == 2


# -- funnels ---------------------------------------------------------------


def test_funnel_ordered_steps_per_visitor():
    events = [
        ev("pageview", "u1", T0),
        ev("signup", "u1", T0 + timedelta(minutes=1)),
        ev("purchase", "u1", T0 + timedelta(minutes=2)),
        ev("pageview", "u2", T0),
        ev("purchase", "u2", T0 + timedelta(minutes=1)),  # skips signup: stops at step 1
        ev("signup", "u3", T0),  # never saw step 1 first
        ev("pageview", "u3", T0 + timedelta(minutes=1)),
    ]
    result = funnel(events, ["pageview", "signup", "purchase"])
    assert [step.visitors for step in result.steps] == [3, 1, 1]
    assert result.steps[1].conversion_from_start == pytest.approx(1 / 3)
    assert result.steps[2].conversion_from_previous == 1.0
    assert result.overall_conversion == pytest.approx(1 / 3)


def test_funnel_path_restricted_step_and_empty():
    events = [
        ev("pageview", "u1", T0, path="/pricing"),
        ev("signup", "u1", T0 + timedelta(minutes=1)),
        ev("pageview", "u2", T0, path="/"),
        ev("signup", "u2", T0 + timedelta(minutes=1)),
    ]
    result = funnel(events, [FunnelStep("pageview", path="/pricing"), "signup"])
    assert [step.visitors for step in result.steps] == [1, 1]
    empty = funnel([], ["pageview", "signup"])
    assert [step.visitors for step in empty.steps] == [0, 0]
    assert empty.overall_conversion == 0.0
    with pytest.raises(InvalidEventError):
        funnel(events, [])


# -- retention -------------------------------------------------------------


def test_retention_weekly_cohorts():
    week = timedelta(weeks=1)
    events = [
        ev("pageview", "u1", T0),
        ev("pageview", "u1", T0 + week),
        ev("pageview", "u1", T0 + 2 * week),
        ev("pageview", "u2", T0 + timedelta(days=2)),  # same week as u1
        ev("pageview", "u2", T0 + 2 * week),  # skips week 1
        ev("pageview", "u3", T0 + week),  # next cohort
    ]
    cohorts = retention_cohorts(events, period="week")
    assert len(cohorts) == 2
    first, second = cohorts
    assert first.cohort_start.isoformat() == "2026-01-05"  # Monday
    assert first.size == 2 and first.retained == (2, 1, 2)
    assert first.retention_rates == (1.0, 0.5, 1.0)
    assert second.size == 1 and second.retained == (1,)


def test_retention_monthly_with_max_offset():
    events = [
        ev("pageview", "u1", datetime(2026, 1, 31, tzinfo=UTC)),
        ev("pageview", "u1", datetime(2026, 3, 1, tzinfo=UTC)),
    ]
    (cohort,) = retention_cohorts(events, period="month", max_offset=3)
    assert cohort.cohort_start.isoformat() == "2026-01-01"
    assert cohort.retained == (1, 0, 1, 0)


# -- dashboard & timeseries ------------------------------------------------


def _dashboard_events():
    return [
        ev("pageview", "u1", T0, path="/", referrer="https://news.example/a"),
        ev("pageview", "u1", T0 + timedelta(minutes=5), path="/pricing"),
        ev("signup", "u1", T0 + timedelta(minutes=6)),
        ev(
            "pageview",
            "u2",
            T0 + timedelta(hours=3),
            path="/",
            referrer="https://news.example/b",
            utm=parse_utm("utm_source=newsletter"),
        ),
    ]


def test_dashboard_aggregates():
    board = dashboard(_dashboard_events())
    assert board.total_events == 4 and board.pageviews == 3 and board.custom_events == 1
    assert board.unique_visitors == 2 and board.sessions == 2
    assert board.bounce_rate == 0.5
    assert [(i.key, i.count) for i in board.top_pages] == [("/", 2), ("/pricing", 1)]
    assert [(i.key, i.count) for i in board.top_referrers] == [("news.example", 2)]
    assert [(i.key, i.count) for i in board.top_events] == [("signup", 1)]
    assert [(i.key, i.count) for i in board.top_sources] == [("newsletter", 1)]
    assert board.to_dict()["unique_visitors"] == 2


def test_dashboard_empty():
    board = dashboard([])
    assert board.total_events == 0 and board.bounce_rate == 0.0 and board.top_pages == ()


def test_timeseries_zero_filled_daily_buckets():
    events = [
        ev("pageview", "u1", T0),
        ev("signup", "u1", T0 + timedelta(hours=2)),
        ev("pageview", "u2", T0 + timedelta(days=2)),
    ]
    buckets = timeseries(events, bucket="day")
    assert [b.events for b in buckets] == [2, 0, 1]
    assert [b.pageviews for b in buckets] == [1, 0, 1]
    assert [b.visitors for b in buckets] == [1, 0, 1]
    assert buckets[0].start == datetime(2026, 1, 5, tzinfo=UTC)


def test_timeseries_explicit_range_and_hourly():
    buckets = timeseries(
        [ev("pageview", "u1", T0 + timedelta(minutes=30))],
        bucket="hour",
        start=T0,
        end=T0 + timedelta(hours=3),
    )
    assert [b.events for b in buckets] == [1, 0, 0]
    assert timeseries([], bucket="day") == []
    with pytest.raises(InvalidEventError):
        timeseries([], bucket="day", start=T0, end=T0)


def test_analytics_facade_queries():
    analytics = Analytics()
    analytics.track_pageview("/", visitor_id="u1", timestamp=T0)
    analytics.track("signup", visitor_id="u1", timestamp=T0 + timedelta(minutes=1))
    analytics.track_pageview("/", visitor_id="u2", timestamp=T0 + timedelta(days=7))
    assert analytics.dashboard().unique_visitors == 2
    assert analytics.funnel(["pageview", "signup"]).overall_conversion == 0.5
    cohorts = analytics.retention(period="week")
    assert [c.size for c in cohorts] == [1, 1]
    assert [b.events for b in analytics.timeseries(bucket="week")] == [2, 1]
    assert len(analytics.events(name="signup")) == 1
