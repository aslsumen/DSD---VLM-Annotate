"""Storage safety tests: generated keys, traversal rejection, size limits.

Every rejection case here must raise :class:`StorageError` on Windows, macOS and
Linux alike: the checks in ``LocalStorage.path_for`` are lexical and deliberately
stricter than any single host filesystem, so the platform must not change the
outcome.
"""

from __future__ import annotations

import errno
import io
import os
from pathlib import Path

import pytest
from app.services.storage import LocalStorage, StorageError


@pytest.fixture()
def storage(tmp_path: Path) -> LocalStorage:
    return LocalStorage(tmp_path / "storage")


def test_save_stream_generates_key_and_checksum(storage: LocalStorage) -> None:
    stored = storage.save_stream(
        io.BytesIO(b"hello world"), subdir="videos/1", suffix=".mp4", max_bytes=1024
    )
    assert stored.key.startswith("videos/1/")
    assert stored.key.endswith(".mp4")
    assert stored.size_bytes == 11
    assert len(stored.sha256) == 64
    assert storage.path_for(stored.key).read_bytes() == b"hello world"


def test_save_stream_rejects_oversize_and_leaves_no_file(storage: LocalStorage) -> None:
    with pytest.raises(StorageError):
        storage.save_stream(io.BytesIO(b"x" * 100), subdir="videos", suffix=".mp4", max_bytes=10)
    leftovers = list(storage.root.rglob("*.part"))
    assert leftovers == []


# Keys that must never resolve.  The backslash cases are written with real
# backslashes (not doubled) so they exercise the same bytes a hostile client
# would send on Windows.
BAD_KEYS = [
    # empty / degenerate
    "",
    # parent-directory traversal, POSIX form
    "../escape.mp4",
    "a/../../b",
    "clips/../videos/file.mp4",
    "..",
    # parent-directory traversal, Windows form
    r"..\secret",
    r"..\escape.mp4",
    r"a\..\b",
    r"clips\nested/file.mp4",
    r"..\..\windows\system32\config\sam",
    # absolute POSIX paths
    "/etc/passwd",
    "/",
    # Windows drive letters, with and without a separator
    "C:foo",
    r"C:\Windows\win.ini",
    "C:/Windows/win.ini",
    # colons in nested components: alternate-data-stream syntax on Windows
    "a:b",
    "clips/a:b.mp4",
    "clips/x.mp4:stream",
    # null byte injection
    "clips/\x00.mp4",
    "\x00",
    # explicit current-directory segment
    "./clips/x.mp4",
]


@pytest.mark.parametrize("bad_key", BAD_KEYS)
def test_path_for_rejects_traversal(storage: LocalStorage, bad_key: str) -> None:
    with pytest.raises(StorageError):
        storage.path_for(bad_key)


@pytest.mark.parametrize("bad_key", BAD_KEYS)
def test_path_for_rejects_before_touching_filesystem(
    storage: LocalStorage, bad_key: str, tmp_path: Path
) -> None:
    """Rejection is lexical, so it happens before any filesystem access.

    That is what keeps the outcome identical across OSes: on Linux an embedded
    null byte would otherwise surface as ``ValueError`` and a malformed path as
    ``OSError``, but validation raises ``StorageError`` first.
    """
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"secret")
    with pytest.raises(StorageError):
        storage.path_for(bad_key)
    assert outside.read_bytes() == b"secret"
    assert list(storage.root.iterdir()) == []


def test_path_for_validates_before_any_filesystem_access(
    storage: LocalStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Validation must run before resolve(), so no key ever reaches the OS.

    Patching ``Path.resolve`` rather than inspecting files afterwards is what
    actually pins the ordering: an implementation that resolved first and only
    then rejected the key would still leave unrelated files untouched.
    """

    def _boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("filesystem touched before key validation")

    monkeypatch.setattr(Path, "resolve", _boom)
    for bad_key in BAD_KEYS:
        with pytest.raises(StorageError):
            storage.path_for(bad_key)


def test_path_for_normalizes_before_resolving(
    storage: LocalStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lexical guard must stop traversal on its own, before resolve() runs.

    Key validation is bypassed on purpose: it would otherwise mask whether
    ``os.path.normpath`` is applied at all, so deleting the normalization step
    would keep the suite green.  With normalization the guard raises; without it
    the guard passes and ``resolve()`` is reached.
    """
    monkeypatch.setattr(LocalStorage, "_validate_key", staticmethod(lambda key: None))

    def _boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("resolve() reached without the lexical guard firing")

    monkeypatch.setattr(Path, "resolve", _boom)
    with pytest.raises(StorageError):
        storage.path_for("../escape.mp4")


def test_path_for_rejects_sibling_sharing_the_root_prefix(
    storage: LocalStorage, tmp_path: Path
) -> None:
    """``relative_to`` must decide containment; a string prefix would accept this.

    ``<root>-evil`` shares the root's string prefix, so a containment check written
    as ``str(candidate).startswith(str(root))`` would let it through.
    """
    sibling = tmp_path / "storage-evil"
    sibling.mkdir()
    (sibling / "secret.txt").write_bytes(b"secret")
    try:
        os.symlink(sibling, storage.root / "evil", target_is_directory=True)
    except (OSError, NotImplementedError):  # pragma: no cover - host dependent
        pytest.skip("symlinks are not available on this host")
    with pytest.raises(StorageError):
        storage.path_for("evil/secret.txt")


def test_path_for_keeps_the_initialized_root_boundary(
    storage: LocalStorage, tmp_path: Path
) -> None:
    """Replacing the root with a symlink must not move the containment boundary.

    ``__init__`` already canonicalized ``self.root``; re-resolving it per call
    would adopt the new target and accept a path outside the original root.
    """
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_bytes(b"secret")
    root = storage.root
    root.rmdir()
    try:
        os.symlink(outside, root, target_is_directory=True)
    except (OSError, NotImplementedError):  # pragma: no cover - host dependent
        pytest.skip("symlinks are not available on this host")
    with pytest.raises(StorageError):
        storage.path_for("secret.txt")


def test_path_for_accepts_nested_key(storage: LocalStorage) -> None:
    path = storage.path_for("clips/1-2-3.mp4")
    assert path.is_relative_to(storage.root)
    assert path == storage.root / "clips" / "1-2-3.mp4"


def test_path_for_propagates_operational_oserror(
    storage: LocalStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A filesystem failure must surface as OSError, never as StorageError.

    ``storage_gc.flush_pending_deletions`` reads ``StorageError`` as "this key
    can never be removed" and deletes the intent row, but retries an ``OSError``.
    Folding a resolution failure into ``StorageError`` would therefore let one
    EIO on a busy mount strand the file forever, with the only record of it
    already discarded.
    """

    def _eio(self: Path, *args: object, **kwargs: object) -> Path:
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(Path, "resolve", _eio)
    with pytest.raises(OSError) as raised:
        storage.path_for("clips/video.mp4")
    assert not isinstance(raised.value, StorageError)
    assert raised.value.errno == errno.EIO


@pytest.mark.parametrize("code", [errno.ENAMETOOLONG, errno.EINVAL])
def test_path_for_maps_malformed_path_errnos_to_storage_error(
    storage: LocalStorage, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    """Only a key that cannot name a path at all is a caller error.

    These two errnos say the path itself is unusable on this host; everything
    else is the filesystem's fault and must stay retryable.
    """

    def _malformed(self: Path, *args: object, **kwargs: object) -> Path:
        raise OSError(code, "malformed path")

    monkeypatch.setattr(Path, "resolve", _malformed)
    with pytest.raises(StorageError):
        storage.path_for("clips/video.mp4")


def test_path_for_is_stable_across_platforms(storage: LocalStorage) -> None:
    """Forward slashes are the only separator we accept, on every OS."""
    nested = storage.path_for("clips/1-2-3.mp4")
    with pytest.raises(StorageError):
        storage.path_for("clips\\1-2-3.mp4")
    assert nested == storage.root / "clips" / "1-2-3.mp4"


def test_path_for_rejects_symlink_escape(storage: LocalStorage, tmp_path: Path) -> None:
    """A lexically valid key that resolves through a symlink outside the root fails."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_bytes(b"secret")
    link = storage.root / "link"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except (OSError, NotImplementedError):  # pragma: no cover - host dependent
        pytest.skip("symlinks are not available on this host")
    with pytest.raises(StorageError):
        storage.path_for("link/secret.txt")


def test_path_for_rejects_symlinked_file_escape(storage: LocalStorage, tmp_path: Path) -> None:
    outside = tmp_path / "secret.txt"
    outside.write_bytes(b"secret")
    link = storage.root / "leak.txt"
    try:
        os.symlink(outside, link)
    except (OSError, NotImplementedError):  # pragma: no cover - host dependent
        pytest.skip("symlinks are not available on this host")
    with pytest.raises(StorageError):
        storage.path_for("leak.txt")


def test_path_for_keeps_symlinks_inside_root(storage: LocalStorage) -> None:
    """A symlink that stays inside the root is still a legal key."""
    target = storage.root / "clips"
    target.mkdir(parents=True)
    (target / "x.mp4").write_bytes(b"x")
    link = storage.root / "alias"
    try:
        os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError):  # pragma: no cover - host dependent
        pytest.skip("symlinks are not available on this host")
    assert storage.path_for("alias/x.mp4").read_bytes() == b"x"


def test_save_stream_rejects_backslash_subdir(storage: LocalStorage) -> None:
    with pytest.raises(StorageError):
        storage.save_stream(io.BytesIO(b"x"), subdir="videos\\", suffix=".mp4", max_bytes=1)
    assert list(storage.root.iterdir()) == []


@pytest.mark.parametrize("bad_subdir", ["../etc", "..", "videos/../../etc", "C:\\Windows"])
def test_save_stream_rejects_traversing_subdir(storage: LocalStorage, bad_subdir: str) -> None:
    with pytest.raises(StorageError):
        storage.save_stream(io.BytesIO(b"x"), subdir=bad_subdir, suffix=".mp4", max_bytes=1)
    assert list(storage.root.iterdir()) == []


def test_delete_is_idempotent(storage: LocalStorage) -> None:
    storage.delete("clips/missing.mp4")
    storage.delete("../../etc/passwd")
    storage.delete(r"..\..\etc\passwd")


def test_exists_rejects_traversal_without_raising(storage: LocalStorage) -> None:
    assert storage.exists("../../etc/passwd") is False
    assert storage.exists(r"..\..\etc\passwd") is False
