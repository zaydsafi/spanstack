"""Tests for spanstack-careers."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from spanstack_careers import (
    Careers,
    DuplicateError,
    InvalidTransitionError,
    JobStatus,
    NotFoundError,
    ResumeMeta,
    Stage,
    ValidationError,
)

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
PDF = ("cv.pdf", 1024, "application/pdf")


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def board(clock):
    return Careers(clock=clock)


@pytest.fixture
def company(board):
    return board.create_company("Acme", location="Berlin")


def make_job(board, company, title="Engineer", publish=True, **kw):
    kw.setdefault("location", "Berlin")
    return board.create_job(company.id, title, publish=publish, **kw)


def test_create_company_and_job_defaults(board, company):
    job = make_job(
        board,
        company,
        publish=False,
        tags=["Python", " API "],
        salary_min="60000",
        salary_max="80000",
        currency="eur",
    )
    assert job.status is JobStatus.DRAFT
    assert job.tags == {"python", "api"}
    assert job.salary_min == Decimal(60000) and job.currency == "EUR"
    assert board.search_jobs() == []  # drafts hidden by default
    assert board.search_jobs(status=None) == [job]
    assert board.companies() == [company]


def test_company_and_job_validation(board, company):
    with pytest.raises(ValidationError):
        board.create_company("  ")
    with pytest.raises(NotFoundError):
        board.create_job("company-999", "X", location="Berlin")
    with pytest.raises(ValidationError):
        make_job(board, company, location=None)  # non-remote needs location
    remote = board.create_job(company.id, "Remote role", remote=True)
    assert remote.location is None and remote.remote


def test_salary_validation(board, company):
    with pytest.raises(ValidationError):
        make_job(board, company, salary_min="10")  # currency required
    with pytest.raises(ValidationError):
        make_job(board, company, currency="EUR")  # currency without salary
    with pytest.raises(ValidationError):
        make_job(board, company, salary_min="90", salary_max="10", currency="EUR")
    with pytest.raises(ValidationError):
        make_job(board, company, salary_min="-1", currency="EUR")
    with pytest.raises(ValidationError):
        make_job(board, company, salary_min=1.5, currency="EUR")  # float rejected
    one_sided = make_job(board, company, salary_min="50000", currency="EUR")
    assert one_sided.salary_max is None


def test_publish_close_reopen(board, company):
    job = make_job(board, company, publish=False)
    board.publish_job(job.id)
    assert job.status is JobStatus.PUBLISHED and job.published_at == NOW
    with pytest.raises(InvalidTransitionError):
        board.publish_job(job.id)
    board.close_job(job.id)
    assert job.closed_at == NOW
    with pytest.raises(InvalidTransitionError):
        board.close_job(job.id)
    board.publish_job(job.id)  # reopen
    assert job.status is JobStatus.PUBLISHED and job.closed_at is None


def test_deadline_rules(board, company, clock):
    with pytest.raises(ValidationError):
        make_job(board, company, deadline=datetime(2026, 2, 1))  # naive
    job = make_job(board, company, publish=False, deadline=NOW - timedelta(days=1))
    with pytest.raises(ValidationError):
        board.publish_job(job.id)
    board.publish_job(job.id, deadline=NOW + timedelta(days=7))
    assert job.is_open(NOW)
    clock.now = NOW + timedelta(days=8)
    assert not job.is_open(clock.now)
    assert board.search_jobs() == []  # past deadline hidden
    assert board.search_jobs(include_expired=True) == [job]
    assert board.close_expired_jobs() == (job.id,)
    assert job.status is JobStatus.CLOSED
    assert board.close_expired_jobs() == ()


def test_search_text_location_remote_tags(board, company):
    make_job(
        board,
        company,
        title="Backend Engineer",
        tags=["python", "api"],
        description="Build services",
    )
    make_job(board, company, title="Designer", location="Munich", tags=["figma"])
    make_job(
        board, company, title="Data Scientist", location=None, remote=True, tags=["python", "ml"]
    )
    titles = lambda rows: sorted(j.title for j in rows)
    assert titles(board.search_jobs("engineer")) == ["Backend Engineer"]
    assert titles(board.search_jobs("acme")) == ["Backend Engineer", "Data Scientist", "Designer"]
    assert titles(board.search_jobs(location="berl")) == ["Backend Engineer"]
    assert titles(board.search_jobs(remote_only=True)) == ["Data Scientist"]
    assert titles(board.search_jobs(tags=["python"])) == ["Backend Engineer", "Data Scientist"]
    assert titles(board.search_jobs(tags=["python", "ml"], match_all_tags=True)) == [
        "Data Scientist"
    ]
    assert titles(board.search_jobs(tags=["python", "figma"])) == [
        "Backend Engineer",
        "Data Scientist",
        "Designer",
    ]


def test_search_salary_filter(board, company):
    make_job(board, company, title="Low", salary_min="30000", salary_max="40000", currency="EUR")
    make_job(board, company, title="High", salary_min="70000", currency="EUR")
    make_job(
        board, company, title="Dollars", salary_min="90000", salary_max="99000", currency="USD"
    )
    make_job(board, company, title="Unpaid listing")
    with pytest.raises(ValidationError):
        board.search_jobs(min_salary="50000")  # currency required
    found = board.search_jobs(currency="EUR", min_salary="50000")
    assert [j.title for j in found] == ["High"]
    found = board.search_jobs(currency="EUR", min_salary="35000")
    assert sorted(j.title for j in found) == ["High", "Low"]  # range can reach it
    assert [j.title for j in board.search_jobs(currency="USD")] == ["Dollars"]


def test_search_sorting_and_paging(board, company, clock):
    make_job(
        board,
        company,
        title="First",
        salary_max="50000",
        currency="EUR",
        deadline=NOW + timedelta(days=30),
    )
    clock.now = NOW + timedelta(hours=1)
    make_job(
        board,
        company,
        title="Second",
        salary_max="90000",
        currency="EUR",
        deadline=NOW + timedelta(days=5),
    )
    clock.now = NOW + timedelta(hours=2)
    make_job(board, company, title="Third")
    titles = lambda rows: [j.title for j in rows]
    assert titles(board.search_jobs()) == ["Third", "Second", "First"]
    assert titles(board.search_jobs(sort="oldest")) == ["First", "Second", "Third"]
    assert titles(board.search_jobs(sort="salary_desc")) == ["Second", "First", "Third"]
    assert titles(board.search_jobs(sort="deadline")) == ["Second", "First", "Third"]
    assert titles(board.search_jobs(limit=1, offset=1)) == ["Second"]
    with pytest.raises(ValidationError):
        board.search_jobs(sort="random")
    with pytest.raises(ValidationError):
        board.search_jobs(limit=-1)


def test_jobs_for_company(board, company):
    other = board.create_company("Globex")
    make_job(board, company, title="A")
    make_job(board, other, title="B", location="Paris")
    assert [j.title for j in board.jobs_for_company(company.id)] == ["A"]
    with pytest.raises(NotFoundError):
        board.jobs_for_company("company-999")


def test_apply_happy_path(board, company):
    job = make_job(board, company)
    app = board.apply(
        job.id, "cand-1", "Ada", email="ADA@Example.com", resume=PDF, cover_note=" Hello "
    )
    assert app.stage is Stage.APPLIED and app.is_live
    assert app.email == "ada@example.com" and app.cover_note == "Hello"
    assert app.resume == ResumeMeta("cv.pdf", 1024, "application/pdf")
    assert [(e.from_stage, e.to_stage) for e in app.history] == [(None, Stage.APPLIED)]
    assert board.applications_for_job(job.id) == [app]
    assert board.applications_for_candidate("cand-1") == [app]


def test_apply_to_unopen_job(board, company, clock):
    draft = make_job(board, company, publish=False)
    with pytest.raises(InvalidTransitionError):
        board.apply(draft.id, "cand-1", "Ada")
    expiring = make_job(board, company, deadline=NOW + timedelta(days=1))
    clock.now = NOW + timedelta(days=2)
    with pytest.raises(InvalidTransitionError):
        board.apply(expiring.id, "cand-1", "Ada")
    with pytest.raises(NotFoundError):
        board.apply("job-999", "cand-1", "Ada")


def test_apply_validation(board, company):
    job = make_job(board, company)
    with pytest.raises(ValidationError):
        board.apply(job.id, " ", "Ada")
    with pytest.raises(ValidationError):
        board.apply(job.id, "cand-1", "Ada", email="not-an-email")
    no_resume = board.apply(job.id, "cand-1", "Ada")  # resume optional
    assert no_resume.resume is None


def test_resume_metadata_validation(board, company):
    job = make_job(board, company)
    bad = [
        ("cv.exe", 100, "application/pdf"),  # extension not allowed
        ("cv.pdf", 0, "application/pdf"),  # empty
        ("cv.pdf", -5, "application/pdf"),  # negative
        ("cv.pdf", "big", "application/pdf"),  # not an int
        ("cv.pdf", 100, "image/png"),  # type/extension mismatch
        ("../cv.pdf", 100, "application/pdf"),  # path in filename
        ("cv", 100, "application/pdf"),  # no extension
        ("cv.pdf", 100, ""),  # missing content type
    ]
    for resume in bad:
        with pytest.raises(ValidationError):
            board.apply(job.id, "cand-1", "Ada", resume=resume)
    ok = board.apply(
        job.id, "cand-1", "Ada", resume=("CV.PDF", 100, "application/pdf; charset=binary")
    )
    assert ok.resume.content_type == "application/pdf"


def test_resume_size_limit_configurable(clock, company):
    small = Careers(clock=clock, max_resume_bytes=100)
    comp = small.create_company("Acme")
    job = small.create_job(comp.id, "X", location="Berlin", publish=True)
    with pytest.raises(ValidationError):
        small.apply(job.id, "c1", "Ada", resume=("cv.pdf", 101, "application/pdf"))
    assert small.apply(job.id, "c1", "Ada", resume=("cv.pdf", 100, "application/pdf"))
    with pytest.raises(ValidationError):
        Careers(max_resume_bytes=0)


def test_resume_types_configurable(clock):
    board = Careers(clock=clock, resume_types={".md": ["text/markdown"]})
    comp = board.create_company("Acme")
    job = board.create_job(comp.id, "X", location="Berlin", publish=True)
    assert board.apply(job.id, "c1", "Ada", resume=("cv.md", 10, "text/markdown"))
    with pytest.raises(ValidationError):
        board.apply(job.id, "c2", "Ben", resume=PDF)


def test_duplicate_application_prevention(board, company):
    job = make_job(board, company)
    other_job = make_job(board, company, title="Other")
    board.apply(job.id, "cand-1", "Ada", email="ada@example.com")
    with pytest.raises(DuplicateError):
        board.apply(job.id, "cand-1", "Ada again")
    with pytest.raises(DuplicateError):  # same email, different candidate id
        board.apply(job.id, "cand-2", "Ada Clone", email="ADA@example.com")
    assert board.apply(other_job.id, "cand-1", "Ada")  # different job is fine
    assert board.apply(job.id, "cand-3", "Ben", email="ben@example.com")


def test_reapply_after_rejection_or_withdrawal(board, company):
    job = make_job(board, company)
    first = board.apply(job.id, "cand-1", "Ada")
    board.reject_application(first.id)
    second = board.apply(job.id, "cand-1", "Ada")
    assert second.id != first.id
    board.withdraw_application(second.id)
    third = board.apply(job.id, "cand-1", "Ada")
    assert third.is_live
    assert len(board.applications_for_candidate("cand-1")) == 3


def test_pipeline_advances_one_step_at_a_time(board, company):
    job = make_job(board, company)
    app = board.apply(job.id, "cand-1", "Ada")
    with pytest.raises(InvalidTransitionError):
        board.move_application(app.id, Stage.INTERVIEW)  # skipping
    with pytest.raises(InvalidTransitionError):
        board.move_application(app.id, Stage.APPLIED)  # same stage
    for stage in (Stage.SCREENING, Stage.INTERVIEW, Stage.OFFER, Stage.HIRED):
        board.move_application(app.id, stage)
    assert app.stage is Stage.HIRED and not app.is_live
    assert [e.to_stage for e in app.history] == [
        Stage.APPLIED,
        Stage.SCREENING,
        Stage.INTERVIEW,
        Stage.OFFER,
        Stage.HIRED,
    ]
    with pytest.raises(InvalidTransitionError):
        board.move_application(app.id, Stage.REJECTED)  # hired is terminal
    with pytest.raises(ValidationError):
        board.move_application(app.id, "promoted")


def test_pipeline_reject_and_backwards(board, company):
    job = make_job(board, company)
    app = board.apply(job.id, "cand-1", "Ada")
    board.move_application(app.id, "screening", note="CV looks good")
    assert app.history[-1].note == "CV looks good"
    with pytest.raises(InvalidTransitionError):
        board.move_application(app.id, Stage.APPLIED)  # backwards
    board.reject_application(app.id, note="Not a fit")
    assert app.stage is Stage.REJECTED
    with pytest.raises(InvalidTransitionError):
        board.move_application(app.id, Stage.SCREENING)


def test_withdraw_rules(board, company):
    job = make_job(board, company)
    app = board.apply(job.id, "cand-1", "Ada")
    board.withdraw_application(app.id)
    assert app.withdrawn_at == NOW and not app.is_live
    with pytest.raises(InvalidTransitionError):
        board.withdraw_application(app.id)
    with pytest.raises(InvalidTransitionError):
        board.move_application(app.id, Stage.SCREENING)


def test_pipeline_counts_and_filters(board, company):
    job = make_job(board, company)
    a = board.apply(job.id, "c1", "A")
    b = board.apply(job.id, "c2", "B")
    c = board.apply(job.id, "c3", "C")
    board.move_application(a.id, Stage.SCREENING)
    board.reject_application(b.id)
    board.withdraw_application(c.id)
    counts = board.pipeline_counts(job.id)
    assert counts == {
        "applied": 0,
        "screening": 1,
        "interview": 0,
        "offer": 0,
        "hired": 0,
        "rejected": 1,
        "withdrawn": 1,
        "total": 3,
    }
    assert board.applications_for_job(job.id, stage="screening") == [a]
    assert board.applications_for_job(job.id, live_only=True) == [a]
    with pytest.raises(ValidationError):
        board.applications_for_job(job.id, stage="nope")


def test_alert_creation_validation(board):
    with pytest.raises(ValidationError):
        board.create_alert("user-1")  # no criteria
    alert = board.create_alert("user-1", tags=["Python"], location="Berlin")
    assert alert.tags == {"python"}
    assert board.alerts_for_user("user-1") == [alert]
    assert board.delete_alert(alert.id) is True
    assert board.delete_alert(alert.id) is False
    with pytest.raises(NotFoundError):
        board.matching_jobs(alert.id)


def test_alert_matching(board, company):
    berlin_py = make_job(board, company, title="Berlin Python", tags=["python"])
    remote_py = make_job(
        board, company, title="Remote Python", location=None, remote=True, tags=["python"]
    )
    make_job(board, company, title="Berlin Design", tags=["figma"])
    make_job(board, company, title="Draft Python", tags=["python"], publish=False)
    alert = board.create_alert("user-1", tags=["python"], location="berlin")
    assert board.matching_jobs(alert.id) == [berlin_py]
    remote_alert = board.create_alert("user-1", tags=["python"], remote_only=True)
    assert board.matching_jobs(remote_alert.id) == [remote_py]
    query_alert = board.create_alert("user-2", query="design")
    assert [j.title for j in board.matching_jobs(query_alert.id)] == ["Berlin Design"]
    assert {a.id for a in board.alerts_matching_job(berlin_py.id)} == {alert.id}
    assert {a.id for a in board.alerts_matching_job(remote_py.id)} == {remote_alert.id}


def test_alerts_matching_closed_or_expired_job(board, company, clock):
    job = make_job(board, company, tags=["python"], deadline=NOW + timedelta(days=1))
    board.create_alert("user-1", tags=["python"])
    assert len(board.alerts_matching_job(job.id)) == 1
    clock.now = NOW + timedelta(days=2)
    assert board.alerts_matching_job(job.id) == []
    assert board.matching_jobs(board.alerts_for_user("user-1")[0].id) == []


def test_stats(board, company):
    make_job(board, company, title="Open")
    make_job(board, company, title="Draft", publish=False)
    job = board.search_jobs()[0]
    board.apply(job.id, "c1", "Ada")
    board.create_alert("user-1", tags=["python"])
    assert board.stats() == {
        "companies": 1,
        "jobs": 2,
        "draft": 1,
        "published": 1,
        "closed": 0,
        "applications": 1,
        "alerts": 1,
    }
