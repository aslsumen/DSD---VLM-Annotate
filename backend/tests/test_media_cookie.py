"""The media-only session cookie that lets ``<video src>`` stream with Range requests.

``<video>`` cannot send ``Authorization``, so ``POST /auth/media-session`` stores the
caller's own session token in an HttpOnly cookie.  Only ``/videos/{id}/stream`` and
``/candidates/{id}/clip`` read it; every other route must keep ignoring it.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app import db
from app.models import Candidate, User, UserSession, utcnow
from sqlalchemy import update
from tests.conftest import (
    accept_invitation,
    auth_header,
    bootstrap_admin,
    create_project,
    invite_user,
    make_video_bytes,
    upload_video,
)
from tests.test_dataset_authz import (
    _add_member,
    _create_dataset,
    _insert_candidates,
    _launch_search,
    _upload_dataset_video,
)

COOKIE = "vlm_media"
RANGE = {"Range": "bytes=0-99"}


def _mint(client, token: str) -> str:
    """Call media-session, return the cookie value, and empty the client's jar.

    Clearing keeps later requests cookie-free unless a test sends one explicitly.
    """
    response = client.post("/api/v1/auth/media-session", headers=auth_header(token))
    assert response.status_code == 204, response.text
    value = response.cookies[COOKIE]
    client.cookies.clear()
    return value


def _with_cookie(value: str) -> dict[str, str]:
    return {"Cookie": f"{COOKIE}={value}"}


def _attrs(set_cookie: str) -> set[str]:
    return {part.strip().lower() for part in set_cookie.split(";")[1:]}


def _fixture(auth_client):
    """Dataset with one uploaded video and one candidate carrying a clip file."""
    admin = bootstrap_admin(auth_client)
    token = admin["access_token"]
    dataset = _create_dataset(auth_client, token)
    video = _upload_dataset_video(auth_client, dataset["id"], token)
    search = _launch_search(auth_client, dataset["id"], token)
    (candidate_id,) = _insert_candidates(
        search["videos"][0]["job_id"], video["id"], search["id"], count=1
    )
    key = "clips/test-clip.mp4"
    path = auth_client.app.state.storage.path_for(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"clip" * 30)
    with db.SessionLocal() as session:
        session.execute(
            update(Candidate).where(Candidate.id == candidate_id).values(clip_storage_key=key)
        )
        session.commit()
    return admin, dataset, video, candidate_id, path.stat().st_size


def test_media_session_sets_an_http_only_strict_cookie(auth_client) -> None:
    admin = bootstrap_admin(auth_client)
    token = admin["access_token"]
    response = auth_client.post("/api/v1/auth/media-session", headers=auth_header(token))
    assert response.status_code == 204
    assert response.content == b""
    header = response.headers["set-cookie"]
    assert header.startswith(f"{COOKIE}={token};")
    attrs = _attrs(header)
    assert {"httponly", "samesite=strict", "path=/api/v1"} <= attrs
    assert "secure" not in attrs  # plain-http test client
    max_age = next(int(a.split("=")[1]) for a in attrs if a.startswith("max-age="))
    expires = datetime.fromisoformat(admin["expires_at"].replace("Z", "+00:00"))
    assert abs(max_age - (expires - utcnow()).total_seconds()) < 5

    # Idempotent: a second call mints the same cookie.
    again = auth_client.post("/api/v1/auth/media-session", headers=auth_header(token))
    assert again.status_code == 204
    assert again.headers["set-cookie"].startswith(f"{COOKIE}={token};")


def test_media_session_is_secure_over_https_and_needs_a_bearer_token(auth_client) -> None:
    token = bootstrap_admin(auth_client)["access_token"]
    response = auth_client.post(
        "https://testserver/api/v1/auth/media-session", headers=auth_header(token)
    )
    assert response.status_code == 204
    assert "secure" in _attrs(response.headers["set-cookie"])

    auth_client.cookies.clear()
    assert auth_client.post("/api/v1/auth/media-session").status_code == 401
    # The cookie itself cannot mint a cookie.
    assert (
        auth_client.post("/api/v1/auth/media-session", headers=_with_cookie(token)).status_code
        == 401
    )


def test_media_session_needs_an_account(client) -> None:
    # Dev mode has no principal to attach a cookie to.
    assert client.post("/api/v1/auth/media-session").status_code == 401


def test_cookie_alone_streams_video_and_clip_with_ranges(auth_client) -> None:
    admin, _, video, candidate_id, clip_size = _fixture(auth_client)
    cookie = _with_cookie(_mint(auth_client, admin["access_token"]))
    size = len(make_video_bytes())

    stream = auth_client.get(f"/api/v1/videos/{video['id']}/stream", headers={**cookie, **RANGE})
    assert stream.status_code == 206
    assert stream.headers["content-range"] == f"bytes 0-{size - 1}/{size}"
    assert stream.content == make_video_bytes()

    clip = auth_client.get(f"/api/v1/candidates/{candidate_id}/clip", headers={**cookie, **RANGE})
    assert clip.status_code == 206
    assert clip.headers["content-range"] == f"bytes 0-99/{clip_size}"

    partial = auth_client.get(
        f"/api/v1/videos/{video['id']}/stream", headers={**cookie, "Range": "bytes=4-7"}
    )
    assert partial.status_code == 206
    assert partial.headers["content-range"] == f"bytes 4-7/{size}"
    assert partial.content == make_video_bytes()[4:8]


def test_media_routes_without_credentials_still_refuse_dataset_rows(auth_client) -> None:
    _, _, video, candidate_id, _ = _fixture(auth_client)
    assert auth_client.get(f"/api/v1/videos/{video['id']}/stream").status_code == 401
    assert auth_client.get(f"/api/v1/candidates/{candidate_id}/clip").status_code == 401


def test_cookie_is_ignored_by_every_other_route(auth_client) -> None:
    admin, dataset, video, _, _ = _fixture(auth_client)
    cookie = _with_cookie(_mint(auth_client, admin["access_token"]))
    for method, path in (
        ("get", "/api/v1/datasets"),
        ("get", f"/api/v1/datasets/{dataset['id']}"),
        ("get", f"/api/v1/videos/{video['id']}"),
        ("get", "/api/v1/auth/me"),
        ("post", "/api/v1/auth/logout"),
    ):
        response = getattr(auth_client, method)(path, headers=cookie)
        assert response.status_code == 401, (method, path, response.text)
    # The refused logout must not have revoked anything.
    stream = auth_client.get(f"/api/v1/videos/{video['id']}/stream", headers={**cookie, **RANGE})
    assert stream.status_code == 206


def test_bearer_header_wins_over_a_cookie(auth_client) -> None:
    admin, _, video, _, _ = _fixture(auth_client)
    response = auth_client.get(
        f"/api/v1/videos/{video['id']}/stream",
        headers={**auth_header(admin["access_token"]), **_with_cookie("not-a-token"), **RANGE},
    )
    assert response.status_code == 206


def test_invalid_cookie_is_invalid_session(auth_client) -> None:
    _, _, video, candidate_id, _ = _fixture(auth_client)
    for path in (
        f"/api/v1/videos/{video['id']}/stream",
        f"/api/v1/candidates/{candidate_id}/clip",
    ):
        response = auth_client.get(path, headers=_with_cookie("garbage"))
        assert response.status_code == 401
        assert response.json()["code"] == "INVALID_SESSION"


def test_expired_session_cookie_is_refused(auth_client) -> None:
    admin, _, video, _, _ = _fixture(auth_client)
    cookie = _with_cookie(_mint(auth_client, admin["access_token"]))
    with db.SessionLocal() as session:
        session.execute(update(UserSession).values(expires_at=utcnow() - timedelta(seconds=1)))
        session.commit()
    response = auth_client.get(f"/api/v1/videos/{video['id']}/stream", headers=cookie)
    assert response.status_code == 401
    assert response.json()["code"] == "INVALID_SESSION"


def test_logout_revokes_the_cookie_and_deletes_it(auth_client) -> None:
    admin, _, video, _, _ = _fixture(auth_client)
    token = admin["access_token"]
    cookie = _with_cookie(_mint(auth_client, token))
    logout = auth_client.post("/api/v1/auth/logout", headers=auth_header(token))
    assert logout.status_code == 204
    deleted = logout.headers["set-cookie"].lower()
    assert deleted.startswith(f"{COOKIE}=")
    assert "max-age=0" in deleted and "path=/api/v1" in deleted

    response = auth_client.get(f"/api/v1/videos/{video['id']}/stream", headers=cookie)
    assert response.status_code == 401
    assert response.json()["code"] == "INVALID_SESSION"


def test_deactivated_user_cookie_is_refused(auth_client) -> None:
    admin, dataset, video, _, _ = _fixture(auth_client)
    invitation = invite_user(auth_client, admin["access_token"], "ana@example.com")
    ana = accept_invitation(auth_client, invitation["token"], "Ana")
    _add_member(auth_client, dataset["id"], admin["access_token"], ana["user"]["id"])
    cookie = _with_cookie(_mint(auth_client, ana["access_token"]))
    url = f"/api/v1/videos/{video['id']}/stream"
    assert auth_client.get(url, headers={**cookie, **RANGE}).status_code == 206

    with db.SessionLocal() as session:
        session.execute(update(User).where(User.id == ana["user"]["id"]).values(is_active=False))
        session.commit()
    response = auth_client.get(url, headers=cookie)
    assert response.status_code == 401
    assert response.json()["code"] == "INVALID_SESSION"


def test_cookie_of_a_non_member_gets_the_same_denial_as_bearer(auth_client) -> None:
    admin, _, video, candidate_id, _ = _fixture(auth_client)
    invitation = invite_user(auth_client, admin["access_token"], "otto@example.com")
    otto = accept_invitation(auth_client, invitation["token"], "Otto")
    cookie = _with_cookie(_mint(auth_client, otto["access_token"]))
    for path in (
        f"/api/v1/videos/{video['id']}/stream",
        f"/api/v1/candidates/{candidate_id}/clip",
    ):
        via_cookie = auth_client.get(path, headers=cookie)
        via_bearer = auth_client.get(path, headers=auth_header(otto["access_token"]))
        assert via_cookie.status_code == via_bearer.status_code == 404
        assert via_cookie.json()["code"] == via_bearer.json()["code"]


def test_dev_mode_media_routes_are_unchanged(client) -> None:
    video = upload_video(client, create_project(client)["id"])
    response = client.get(f"/api/v1/videos/{video['id']}/stream", headers=RANGE)
    assert response.status_code == 206
    assert response.content == make_video_bytes()
