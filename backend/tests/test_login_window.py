"""Sign-in failure history under clock changes, lock contention and damaged data (NFR-14)."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing, nullcontext
from datetime import timedelta

import pytest
from app import db
from app.api import auth
from app.config import Settings
from app.models import User, UserSession, utcnow
from pydantic import ValidationError
from sqlalchemy import event, select, text
from sqlalchemy.exc import OperationalError
from tests.conftest import auth_header, bootstrap_admin

EMAIL = "admin@example.com"
PASSWORD = "admin-password"


@pytest.fixture()
def user_id(auth_client) -> int:
    return bootstrap_admin(auth_client)["user"]["id"]


@pytest.fixture()
def clock(monkeypatch):
    class Clock:
        now = utcnow()

    monkeypatch.setattr(auth, "utcnow", lambda: Clock.now)
    return Clock


def _login(client, email: str = EMAIL, password: str = "wrong-password"):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def _user(user_id: int) -> User:
    with db.SessionLocal() as session:
        return session.get(User, user_id)


def _store(user_id: int, raw, first=None) -> None:
    """Write the column as raw SQL, the way a damaged row would hold it."""
    with db.SessionLocal() as session:
        session.get(User, user_id).first_failed_login_at = first
        session.flush()
        session.execute(
            text("UPDATE users SET additional_failed_login_times = :raw WHERE id = :id"),
            {"raw": raw, "id": user_id},
        )
        session.commit()


# --- clock changes -------------------------------------------------------------


def test_failures_after_a_backward_clock_correction_do_not_lock(auth_client, user_id, clock) -> None:
    start = clock.now
    assert _login(auth_client).status_code == _login(auth_client).status_code == 401
    clock.now = start - timedelta(hours=1)
    assert _login(auth_client).status_code == 401
    user = _user(user_id)
    assert user.locked_until is None and user.failed_login_count == 1
    assert _login(auth_client, password=PASSWORD).status_code == 200


def test_future_failures_count_once_the_clock_reaches_them(auth_client, user_id, clock) -> None:
    start = clock.now
    _login(auth_client)
    _login(auth_client)  # two failures at the same instant
    clock.now = start - timedelta(minutes=1)
    # Threshold 3: the two later failures do not count yet, only this one does.
    _login(auth_client)
    assert _user(user_id).locked_until is None
    clock.now = start  # The upper bound is included: (start - 15 min, start].
    _login(auth_client)
    assert _user(user_id).locked_until == start + timedelta(minutes=5)


def test_clock_recovery_keeps_both_failures_after_earlier_attempt_expires(
    auth_client, user_id, clock
) -> None:
    start = clock.now
    for minutes in (0, 0, -1):
        clock.now = start + timedelta(minutes=minutes)
        assert _login(auth_client).status_code == 401
    user = _user(user_id)
    assert user.locked_until is None and user.failed_login_count == 1
    # The attempt at -1 expires exactly now. Both attempts at 0 still count.
    clock.now = start + timedelta(minutes=14)
    assert _login(auth_client).status_code == 401
    user = _user(user_id)
    assert user.locked_until == clock.now + timedelta(minutes=5)
    assert user.first_failed_login_at is user.additional_failed_login_times is None
    assert _login(auth_client, password=PASSWORD).status_code == 401


def test_forward_recovery_expires_old_failures(auth_client, user_id, clock) -> None:
    start = clock.now
    _login(auth_client)
    clock.now = start - timedelta(hours=1)
    _login(auth_client)
    clock.now = start + timedelta(minutes=15)  # The first failure expires exactly here.
    _login(auth_client)
    user = _user(user_id)
    assert (user.failed_login_count, user.first_failed_login_at) == (1, clock.now)
    assert user.additional_failed_login_times is None and user.locked_until is None


@pytest.mark.parametrize("originals", [(0, 10, 20, 30), (0, 0, 0, 0)], ids=["distinct", "identical"])
@pytest.mark.parametrize("second_step", [-200, -100], ids=["two_steps_back", "one_step_back"])
def test_repeated_backward_clock_steps_forget_no_failure(
    auth_client, auth_settings, user_id, clock, monkeypatch, originals, second_step
) -> None:
    monkeypatch.setattr(auth_settings, "auth_max_failed_logins", 5)
    start = clock.now
    for offset in (*originals, -100, second_step):
        clock.now = start + timedelta(milliseconds=offset)
        assert _login(auth_client).status_code == 401
        assert _user(user_id).locked_until is None
    # The attempts before the start have expired, the four original ones have not.
    clock.now = start + timedelta(milliseconds=899_950)
    assert _login(auth_client).status_code == 401
    assert _user(user_id).locked_until == clock.now + timedelta(minutes=5)
    assert _login(auth_client, password=PASSWORD).status_code == 401


def test_a_full_history_locks_instead_of_forgetting(auth_client, user_id, clock, caplog) -> None:
    limit = auth.FAILURE_HISTORY_FACTOR * 3  # the threshold of the test settings
    start = clock.now
    for step in range(limit):  # One failure after each backward step: never three in a window.
        clock.now = start - timedelta(hours=step)
        assert _login(auth_client).status_code == 401
    user = _user(user_id)
    assert user.locked_until is None and user.failed_login_count == 1
    assert len(user.additional_failed_login_times) == limit - 1
    assert _login(auth_client).status_code == 401
    user = _user(user_id)
    assert user.locked_until == clock.now + timedelta(minutes=5)
    assert user.first_failed_login_at is user.additional_failed_login_times is None
    assert "dated in the future" in caplog.text and EMAIL not in caplog.text
    clock.now = user.locked_until
    assert _login(auth_client, password=PASSWORD).status_code == 200


def test_mixed_failures_keep_every_unexpired_one(settings, clock) -> None:
    now = clock.now
    config = Settings(database_url=settings.database_url, auth_max_failed_logins=4)
    stamps = [now + timedelta(minutes=m) for m in (30, -20, 90, 0, -15, 60, -1)]
    user = User(id=1, first_failed_login_at=stamps[0],
                additional_failed_login_times=[stamp.isoformat() for stamp in stamps[1:]])
    auth._count_failed_login(user, config, now - timedelta(seconds=30))
    # In (now - 15 min 30 s, now - 30 s]: minutes -15 and -1, and this attempt.
    assert user.failed_login_count == 3 and user.locked_until is None
    kept = [user.first_failed_login_at.isoformat(), *user.additional_failed_login_times]
    assert kept == [(now + timedelta(seconds=s)).isoformat() for s in (-900, -60, -30, 0, 1800, 3600, 5400)]


# --- lock contention -------------------------------------------------------------


def test_a_busy_database_gives_every_email_the_same_answer(auth_client, user_id, clock, monkeypatch, caplog) -> None:
    monkeypatch.setattr(auth, "SIGN_IN_LOCK_WAIT_SECONDS", 0.05)
    _login(auth_client)
    before = _user(user_id)

    def answers():
        return [
            (response.status_code, response.json())
            for response in (
                _login(auth_client, "nobody@example.com"),
                _login(auth_client),
                _login(auth_client, password=PASSWORD),
            )
        ]

    with closing(sqlite3.connect(db.engine.url.database, isolation_level=None)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        open_account = answers()
        writer.execute("ROLLBACK")
        with db.SessionLocal() as session:
            session.get(User, user_id).locked_until = clock.now + timedelta(minutes=5)
            session.commit()
        writer.execute("BEGIN IMMEDIATE")
        locked_account = answers()
        writer.execute("ROLLBACK")

    assert {status for status, _ in open_account + locked_account} == {503}
    assert all(body == open_account[0][1] for _, body in open_account + locked_account)
    assert open_account[0][1]["code"] == "SIGN_IN_BUSY"
    assert EMAIL not in caplog.text
    # Nothing was recorded, and the connections are usable and wait normally again.
    after = _user(user_id)
    assert (after.failed_login_count, after.first_failed_login_at) == (1, before.first_failed_login_at)
    clock.now += timedelta(minutes=5)
    assert _login(auth_client, password=PASSWORD).status_code == 200
    with db.engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA busy_timeout").scalar() == 30_000


def test_a_short_wait_for_another_writer_still_counts_the_failure(auth_client, user_id) -> None:
    import threading

    with closing(
        sqlite3.connect(db.engine.url.database, isolation_level=None, check_same_thread=False)
    ) as writer:
        writer.execute("BEGIN IMMEDIATE")
        release = threading.Timer(0.6, writer.execute, ("ROLLBACK",))
        release.start()
        assert _login(auth_client).status_code == 401
        release.join()
    assert _user(user_id).failed_login_count == 1


def test_other_database_errors_are_not_reported_as_contention(auth_client, user_id, monkeypatch) -> None:
    def broken(*_args):
        raise OperationalError("SELECT", {}, sqlite3.OperationalError("disk I/O error"))

    monkeypatch.setattr(auth, "_lock_account", broken)
    with pytest.raises(OperationalError):
        _login(auth_client)


@pytest.mark.parametrize("attribute", ["sqlstate", "pgcode"])
def test_a_postgresql_row_lock_timeout_answers_like_an_unknown_email(
    auth_client, user_id, monkeypatch, attribute
) -> None:
    timeout = type("LockNotAvailable", (Exception,), {attribute: "55P03"})()

    def busy_row(*_args):
        raise OperationalError("SELECT ... FOR UPDATE", {}, timeout)

    unknown = _login(auth_client, "nobody@example.com")
    monkeypatch.setattr(auth, "_lock_account", busy_row)
    monkeypatch.setattr(db.engine.dialect, "name", "postgresql")
    monkeypatch.setattr(auth, "bounded_lock_wait", lambda *_args: nullcontext())
    known = _login(auth_client, password=PASSWORD)
    assert (known.status_code, known.json()) == (unknown.status_code, unknown.json())
    assert known.status_code == 401


@pytest.mark.parametrize(("statement", "password"), [
    ("SELECT users.", "wrong-password"),
    ("UPDATE users SET", "wrong-password"),
    ("INSERT INTO user_sessions", PASSWORD),
])
def test_postgresql_sign_in_timeout_rolls_back_the_whole_attempt(
    auth_client, user_id, monkeypatch, caplog, statement, password
):
    unknown = _login(auth_client, "nobody@example.com")
    assert _login(auth_client).status_code == 401
    before = _user(user_id)
    with db.SessionLocal() as session:
        sessions = session.scalars(select(UserSession.id)).all()
    timeout = type("LockNotAvailable", (Exception,), {"sqlstate": "55P03"})()
    reached = []

    def interrupt(_conn, _cursor, sql, *_args):
        if sql.startswith(statement):
            reached.append(statement)
            raise OperationalError(statement, {}, timeout)

    # Keep the session open so request cleanup cannot hide a missing rollback.
    with db.SessionLocal() as session, monkeypatch.context() as patch:
        patch.setitem(auth_client.app.dependency_overrides, auth.get_db, lambda: session)
        patch.setattr(db.engine.dialect, "name", "postgresql")
        patch.setattr(auth, "bounded_lock_wait", lambda *_args: nullcontext())
        event.listen(db.engine, "after_cursor_execute", interrupt)
        try:
            response = _login(auth_client, password=password)
        finally:
            event.remove(db.engine, "after_cursor_execute", interrupt)
        assert reached == [statement]
        assert not session.in_transaction()
    assert (response.status_code, response.json()) == (unknown.status_code, unknown.json())
    assert not response.headers.get("set-cookie")
    assert EMAIL not in caplog.text and password not in caplog.text
    after = _user(user_id)
    assert (after.failed_login_count, after.first_failed_login_at) == (1, before.first_failed_login_at)
    with db.SessionLocal() as session:
        assert session.scalars(select(UserSession.id)).all() == sessions
    assert _login(auth_client, password=PASSWORD).status_code == 200


def test_other_sign_in_write_errors_propagate(auth_client, user_id, monkeypatch):
    def broken_commit(_session):
        raise OperationalError("COMMIT", {}, sqlite3.OperationalError("disk I/O error"))

    monkeypatch.setattr(db.SessionLocal.class_, "commit", broken_commit)
    with pytest.raises(OperationalError, match="disk I/O error"):
        _login(auth_client)


def test_login_does_not_read_again_after_committing_the_session(auth_client, user_id, monkeypatch):
    with db.SessionLocal() as session:
        monkeypatch.setitem(auth_client.app.dependency_overrides, auth.get_db, lambda: session)
        response = _login(auth_client, password=PASSWORD)
        assert response.status_code == 200
        assert response.json()["user"]["id"] == user_id
        # A refresh after commit would have opened another transaction.
        assert not session.in_transaction()


# --- damaged stored history --------------------------------------------------------

DAMAGED = [
    '["not a date"]', "[null, 3, {}]", '["0001-01-01T00:00:00+14:00"]', "5", "-1.5", "true", '"text"',
    "{}", "{not json", "", "[", "[" * 100_000,
]


@pytest.mark.parametrize("raw", ["not a date", 42, "0001-01-01T00:00:00+14:00"])
def test_bad_first_failure_keeps_lock_and_other_timestamps(
    auth_client, user_id, clock, caplog, raw
) -> None:
    previous = clock.now - timedelta(minutes=1)
    until = clock.now + timedelta(minutes=1)
    with db.SessionLocal() as session:
        user = session.get(User, user_id)
        user.additional_failed_login_times = [previous.isoformat()]
        user.locked_until = until
        session.execute(
            text("UPDATE users SET first_failed_login_at = :raw WHERE id = :id"),
            {"raw": raw, "id": user_id},
        )
        session.commit()
    assert _login(auth_client, password=PASSWORD).status_code == 401
    assert _user(user_id).locked_until == until
    clock.now = until
    assert _login(auth_client).status_code == 401
    user = _user(user_id)
    assert (user.first_failed_login_at, user.failed_login_count) == (previous, 2)
    assert user.additional_failed_login_times == [until.isoformat()]
    assert "unreadable" in caplog.text
    assert "not a date" not in caplog.text


def test_correct_password_repairs_bad_first_failure(auth_client, user_id) -> None:
    with db.SessionLocal() as session:
        session.execute(
            text("UPDATE users SET first_failed_login_at = 'bad' WHERE id = :id"),
            {"id": user_id},
        )
        session.commit()
    assert _login(auth_client, password=PASSWORD).status_code == 200
    with db.SessionLocal() as session:
        assert session.execute(text("SELECT first_failed_login_at FROM users")).scalar_one() is None


@pytest.mark.parametrize("raw", DAMAGED, ids=lambda raw: raw[:30])
def test_damaged_history_is_ignored_then_repaired(auth_client, user_id, clock, raw) -> None:
    first = clock.now - timedelta(minutes=1)
    _store(user_id, raw, first)
    assert _login(auth_client).status_code == 401
    user = _user(user_id)
    # The readable failure still counts, and the column is valid again.
    assert (user.failed_login_count, user.first_failed_login_at) == (2, first)
    assert user.additional_failed_login_times == [clock.now.isoformat()]
    assert _login(auth_client).status_code == 401
    assert _user(user_id).locked_until == clock.now + timedelta(minutes=5)


@pytest.mark.parametrize("raw", DAMAGED, ids=lambda raw: raw[:30])
def test_a_correct_password_repairs_damaged_history(auth_client, user_id, raw) -> None:
    _store(user_id, raw)
    signed_in = _login(auth_client, password=PASSWORD)
    assert signed_in.status_code == 200
    listing = auth_client.get("/api/v1/auth/users", headers=auth_header(signed_in.json()["access_token"]))
    assert listing.status_code == 200
    with db.SessionLocal() as session:
        assert session.execute(text("SELECT additional_failed_login_times FROM users")).scalar() is None


def test_damaged_history_keeps_an_active_lock(auth_client, user_id, clock) -> None:
    with db.SessionLocal() as session:
        session.get(User, user_id).locked_until = clock.now + timedelta(minutes=5)
        session.commit()
    _store(user_id, "{not json")
    assert _login(auth_client, password=PASSWORD).status_code == 401
    assert _user(user_id).locked_until == clock.now + timedelta(minutes=5)
    clock.now += timedelta(minutes=5)
    assert _login(auth_client, password=PASSWORD).status_code == 200


def test_readable_entries_survive_next_to_damaged_ones(auth_client, user_id, clock) -> None:
    naive = (clock.now - timedelta(minutes=2)).replace(tzinfo=None).isoformat()  # read as UTC
    _store(user_id, json.dumps(["bad", naive]))
    assert _login(auth_client).status_code == 401
    user = _user(user_id)
    assert (user.failed_login_count, user.first_failed_login_at) == (2, clock.now - timedelta(minutes=2))


# --- settings --------------------------------------------------------------------


@pytest.mark.parametrize(("field", "maximum"), [
    ("auth_max_failed_logins", 100),
    ("auth_failed_login_window_minutes", 10_080),
    ("auth_lockout_minutes", 10_080),
])
def test_lockout_settings_have_a_maximum(settings, field, maximum) -> None:
    assert getattr(Settings(database_url=settings.database_url, **{field: maximum}), field) == maximum
    for value in (maximum + 1, 2_147_483_647):
        with pytest.raises(ValidationError, match=field):
            Settings(database_url=settings.database_url, **{field: value})


def test_history_is_bounded_at_the_largest_threshold(settings, clock) -> None:
    config = Settings(database_url=settings.database_url, auth_max_failed_logins=100)
    user = User(id=1, additional_failed_login_times=[(clock.now + timedelta(days=1)).isoformat()] * 900)
    for _ in range(99):
        auth._count_failed_login(user, config, clock.now)
    assert user.locked_until is None and user.failed_login_count == 99
    assert auth._stored_failures(user) == [clock.now] * 99 + [clock.now + timedelta(days=1)] * 900
    auth._count_failed_login(user, config, clock.now)
    assert user.locked_until == clock.now + timedelta(minutes=15)
