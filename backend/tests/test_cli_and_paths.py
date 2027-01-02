"""Data-dir resolution, VLM_ENV_FILE and the create-admin CLI."""

from __future__ import annotations

import io

import pytest
from app import cli
from app.config import REPO_ROOT, Settings, get_settings, reset_settings_cache
from sqlalchemy.engine import make_url
from tests.conftest import login_user


@pytest.fixture()
def clean_env(monkeypatch):
    for name in ("VLM_DATA_DIR", "VLM_DATABASE_URL", "VLM_ENV_FILE"):
        monkeypatch.delenv(name, raising=False)
    yield monkeypatch
    reset_settings_cache()


def test_default_is_repo_data(clean_env) -> None:
    s = Settings(_env_file=None)
    assert s.data_dir == REPO_ROOT / "data"
    assert s.database_url == f"sqlite:///{(REPO_ROOT / 'data' / 'vlm_annotate.db').as_posix()}"


def test_data_dir_alone_moves_the_database(clean_env, tmp_path) -> None:
    clean_env.setenv("VLM_DATA_DIR", str(tmp_path / "d"))
    s = Settings(_env_file=None)
    assert s.database_url == f"sqlite:///{(tmp_path / 'd' / 'vlm_annotate.db').as_posix()}"


def test_relative_paths_resolve_against_repo_root_not_cwd(clean_env, tmp_path) -> None:
    clean_env.chdir(tmp_path)
    clean_env.setenv("VLM_DATA_DIR", "rel-data")
    assert Settings(_env_file=None).data_dir == REPO_ROOT / "rel-data"
    assert Settings(_env_file=None).database_url.endswith("/rel-data/vlm_annotate.db")
    clean_env.setenv("VLM_DATABASE_URL", "sqlite:///./other/x.db")
    s = Settings(_env_file=None)
    # The URL is percent-encoded, so compare the decoded path (the clone may hold an accent).
    assert make_url(s.database_url).database == (REPO_ROOT / "other" / "x.db").as_posix()


def test_explicit_url_wins(clean_env, tmp_path) -> None:
    clean_env.setenv("VLM_DATA_DIR", str(tmp_path))
    clean_env.setenv("VLM_DATABASE_URL", "postgresql+psycopg://u:pw@h/db")
    assert Settings(_env_file=None).database_url == "postgresql+psycopg://u:pw@h/db"
    clean_env.setenv("VLM_DATABASE_URL", "sqlite:///:memory:")
    assert Settings(_env_file=None).database_url == "sqlite:///:memory:"
    abs_url = f"sqlite:///{(tmp_path / 'a.db').as_posix()}"
    clean_env.setenv("VLM_DATABASE_URL", abs_url)
    assert Settings(_env_file=None).database_url == abs_url


def test_vlm_env_file_is_used_instead_of_default_env_files(clean_env, tmp_path) -> None:
    env = tmp_path / "x.env"
    env.write_text(f"VLM_DATA_DIR={tmp_path / 'from-file'}\n")
    clean_env.setenv("VLM_ENV_FILE", str(env))
    reset_settings_cache()
    s = get_settings()
    assert s.data_dir == tmp_path / "from-file"
    assert s.database_url.endswith("from-file/vlm_annotate.db")
    assert (tmp_path / "from-file" / "storage").is_dir()


def test_vlm_env_file_missing_fails_loudly(clean_env, tmp_path) -> None:
    clean_env.setenv("VLM_ENV_FILE", str(tmp_path / "nope.env"))
    reset_settings_cache()
    with pytest.raises(FileNotFoundError, match="VLM_ENV_FILE"):
        get_settings()


def _stdin(monkeypatch, text: str) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(text))


def test_create_admin_can_log_in_and_duplicate_exits_1(auth_client, monkeypatch, capsys) -> None:
    argv = ["create-admin", "--email", "Boss@Example.com", "--name", " Boss ", "--password-stdin"]
    _stdin(monkeypatch, "cli-password\n")
    assert cli.main(argv) == 0
    session = login_user(auth_client, "boss@example.com", "cli-password")
    assert session["user"]["role"] == "administrator"
    assert session["user"]["full_name"] == "Boss"

    _stdin(monkeypatch, "cli-password\n")
    assert cli.main(argv) == 1
    assert "already exists" in capsys.readouterr().err


def test_create_admin_rejects_short_password(auth_client, monkeypatch, capsys) -> None:
    _stdin(monkeypatch, "short\n")
    argv = ["create-admin", "--email", "a@b.co", "--name", "A", "--password-stdin"]
    assert cli.main(argv) == 1
    assert "at least" in capsys.readouterr().err
