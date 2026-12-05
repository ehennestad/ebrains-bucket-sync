import math
import os
import sys
import time

import pytest
from ebrains_storage.exceptions import ClientHttpError, TokenExpired, Unauthorized

import ebrains_bucket_sync.local as local_module
from ebrains_bucket_sync.auth import AuthError
from ebrains_bucket_sync.engine import (
    DOWNLOAD_PART_SUFFIX,
    LocalFileChanged,
    SizeMismatchError,
    SyncEvent,
    SyncRefused,
    download_object,
    sync_from_bucket,
    sync_to_bucket,
)
from ebrains_bucket_sync.local import local_file_entry
from ebrains_bucket_sync.model import SyncOptions, SyncWarning

from .conftest import CountingStorage, FakeStorage, utc, write

NO_WAIT = {"sleep": lambda seconds: None}

needs_symlinks = pytest.mark.skipif(
    sys.platform == "win32", reason="Creating symbolic links needs a privilege on Windows."
)
needs_permissions = pytest.mark.skipif(
    sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="Needs POSIX permissions that apply to the user.",
)


def statuses(results):
    return {r.path: (r.action, r.reason, r.status) for r in results}


def test_uploads_new_and_changed_files_and_keeps_extraneous(folder, storage: FakeStorage):
    write(folder, "new.txt", b"n")
    write(folder, "same.txt", b"ss")
    write(folder, "grown.txt", b"ggg")
    storage.put("b", "same.txt", b"ss")
    storage.put("b", "grown.txt", b"g")
    storage.put("b", "extra.txt", b"e")

    results = sync_to_bucket(folder, "b", storage, **NO_WAIT)

    assert statuses(results) == {
        "extra.txt": ("none", "extraneous", ""),
        "grown.txt": ("upload", "size", "done"),
        "new.txt": ("upload", "new", "done"),
        "same.txt": ("none", "unchanged", ""),
    }
    assert storage.content("b", "grown.txt") == b"ggg"
    assert storage.content("b", "new.txt") == b"n"
    assert "extra.txt" in storage.buckets["b"]


def test_uploads_file_changed_after_the_object_was_uploaded(folder, storage: FakeStorage):
    write(folder, "a.txt", b"a")
    storage.put("b", "a.txt", b"x", last_modified=FakeStorage.UPLOADED_BEFORE_LOCAL)

    results = sync_to_bucket(folder, "b", storage, **NO_WAIT)

    assert statuses(results)["a.txt"] == ("upload", "newer", "done")


def test_object_names_carry_the_prefix_and_paths_do_not(folder, storage: FakeStorage):
    write(folder, "sub/a.txt", b"a")
    storage.put("b", "results/old.txt", b"o")
    storage.put("b", "elsewhere/x.txt", b"x")

    results = sync_to_bucket(
        folder, "b", storage, SyncOptions(prefix="/results", delete=True), **NO_WAIT
    )

    assert [r.path for r in results] == ["old.txt", "sub/a.txt"]
    assert storage.uploaded == [("b", "results/sub/a.txt")]
    assert storage.deleted == [("b", "results/old.txt")]
    assert "elsewhere/x.txt" in storage.buckets["b"]


def test_dry_run_changes_nothing(folder, storage: FakeStorage):
    write(folder, "a.txt", b"a")
    storage.put("b", "extra.txt", b"e")

    results = sync_to_bucket(folder, "b", storage, SyncOptions(dry_run=True, delete=True))

    assert statuses(results) == {
        "a.txt": ("upload", "new", "planned"),
        "extra.txt": ("delete", "extraneous", "planned"),
    }
    assert storage.uploaded == [] and storage.deleted == []


def test_dry_run_shows_a_refusal_instead_of_stopping(folder, storage: FakeStorage):
    storage.put("b", "extra.txt", b"e")
    events = []

    results = sync_to_bucket(
        folder, "b", storage, SyncOptions(dry_run=True, delete=True), on_event=events.append
    )

    assert results[0].status == "skipped"
    assert "would delete all 1 file(s)" in results[0].message
    assert events[-1].kind == "planned" and "would delete all" in events[-1].message
    assert storage.deleted == []


def test_deletes_extraneous_objects_when_asked(folder, storage: FakeStorage):
    write(folder, "a.txt", b"a")
    storage.put("b", "extra.txt", b"e")

    results = sync_to_bucket(folder, "b", storage, SyncOptions(delete=True), **NO_WAIT)

    assert statuses(results)["extra.txt"] == ("delete", "extraneous", "done")
    assert storage.deleted == [("b", "extra.txt")]


def test_leaves_excluded_files_alone_on_both_sides(folder, storage: FakeStorage):
    write(folder, "keep.txt", b"k")
    write(folder, "scratch.tmp", b"t")
    storage.put("b", "old.tmp", b"o")
    options = SyncOptions(delete=True, exclude=["*.tmp"])

    results = sync_to_bucket(folder, "b", storage, options, **NO_WAIT)

    assert [r.path for r in results] == ["keep.txt"]
    assert "old.tmp" in storage.buckets["b"]


def test_never_syncs_the_part_file_of_an_interrupted_download(folder, storage: FakeStorage):
    write(folder, "a.dat", b"a")
    # Left behind by a download that was killed before download_object could remove it
    write(folder, f"a.dat.k3x9{DOWNLOAD_PART_SUFFIX}", b"partial")
    storage.put("b", f"old.dat.z1{DOWNLOAD_PART_SUFFIX}", b"p")

    results = sync_to_bucket(folder, "b", storage, SyncOptions(delete=True), **NO_WAIT)

    assert [r.path for r in results] == ["a.dat"]
    assert storage.uploaded == [("b", "a.dat")]
    assert storage.deleted == []


def test_never_uploads_a_multipart_manifest(folder, storage: FakeStorage):
    write(folder, "big.dat", b"d")
    write(folder, "big.dat.multipart_manifest.json", b"{}")

    results = sync_to_bucket(folder, "b", storage, **NO_WAIT)

    assert [r.path for r in results] == ["big.dat"]


def test_leftover_names_are_matched_in_lowercase_on_the_file_itself(folder, storage: FakeStorage):
    # As the MATLAB toolbox matches them: a folder of such a name, a name in
    # another case and a name without the leading "." are ordinary files
    write(folder, "a.sync-part/b.txt", b"b")
    write(folder, "Report.SYNC-PART", b"r")
    write(folder, "multipart_manifest.json", b"{}")

    results = sync_to_bucket(folder, "b", storage, **NO_WAIT)

    assert [r.path for r in results] == [
        "Report.SYNC-PART",
        "a.sync-part/b.txt",
        "multipart_manifest.json",
    ]


@needs_permissions
def test_unreadable_folder_holds_back_deletions(folder, storage: FakeStorage):
    write(folder, "a.txt", b"a")
    write(folder, "locked/b.txt", b"b")
    storage.put("b", "a.txt", b"a")
    storage.put("b", "locked/b.txt", b"b")
    storage.put("b", "extra.txt", b"e")
    (folder / "locked").chmod(0o000)
    try:
        with pytest.warns(SyncWarning, match="could not be read"):
            results = sync_to_bucket(folder, "b", storage, SyncOptions(delete=True), **NO_WAIT)
    finally:
        (folder / "locked").chmod(0o755)

    assert statuses(results) == {
        "a.txt": ("none", "unchanged", ""),
        "extra.txt": ("delete", "extraneous", "skipped"),
        "locked/b.txt": ("delete", "extraneous", "skipped"),
    }
    assert results[1].message == "Not deleted, since a local folder could not be read."
    assert storage.deleted == []


@needs_permissions
def test_dry_run_reports_the_deletions_an_unreadable_folder_holds_back(folder, storage):
    write(folder, "locked/b.txt", b"b")
    write(folder, "a.txt", b"a")
    storage.put("b", "extra.txt", b"e")
    (folder / "locked").chmod(0o000)
    try:
        with pytest.warns(SyncWarning, match="could not be read"):
            results = sync_to_bucket(
                folder, "b", storage, SyncOptions(delete=True, dry_run=True), **NO_WAIT
            )
    finally:
        (folder / "locked").chmod(0o755)

    assert statuses(results)["extra.txt"] == ("delete", "extraneous", "skipped")
    assert results[1].message == "Not deleted, since a local folder could not be read."


@needs_symlinks
def test_linked_folder_holds_back_deletions_unless_excluded(folder, tmp_path, storage):
    outside = tmp_path / "outside"
    write(outside, "elsewhere.txt", b"e")
    write(folder, "a.txt", b"a")
    (folder / "link").symlink_to(outside, target_is_directory=True)
    storage.put("b", "a.txt", b"a")
    storage.put("b", "link/elsewhere.txt", b"e")

    with pytest.warns(SyncWarning, match="are symbolic links"):
        results = sync_to_bucket(folder, "b", storage, SyncOptions(delete=True), **NO_WAIT)
    excluded = sync_to_bucket(
        folder, "b", storage, SyncOptions(delete=True, exclude=["link"]), **NO_WAIT
    )

    assert statuses(results)["link/elsewhere.txt"] == ("delete", "extraneous", "skipped")
    assert results[1].message == "Not deleted, since a local folder is a symbolic link."
    assert statuses(excluded) == {"a.txt": ("none", "unchanged", "")}
    assert storage.deleted == []


def test_refuses_to_empty_bucket_from_empty_folder(folder, storage: FakeStorage):
    storage.put("b", "a.txt", b"a")

    with pytest.raises(SyncRefused) as info:
        sync_to_bucket(folder, "b", storage, SyncOptions(delete=True))

    assert info.value.code == "EmptySource"
    assert storage.deleted == []


def test_stops_before_more_deletions_than_allowed(folder, storage: FakeStorage):
    write(folder, "a.txt", b"a")
    storage.put("b", "x.txt", b"x")
    storage.put("b", "y.txt", b"y")

    with pytest.raises(SyncRefused) as info:
        sync_to_bucket(folder, "b", storage, SyncOptions(delete=True, max_delete=1))

    assert info.value.code == "TooManyDeletions"
    assert storage.deleted == []


def test_where_case_is_ignored_an_object_named_like_a_local_file_is_not_deleted(
    folder, storage: FakeStorage
):
    write(folder, "data.txt", b"d")
    storage.put("b", "data.txt", b"d")
    storage.put("b", "Data.txt", b"other")
    storage.put("b", "extra.txt", b"e")

    with pytest.warns(SyncWarning, match="differs only in case from a local file"):
        results = sync_to_bucket(
            folder, "b", storage, SyncOptions(delete=True, max_delete=1), ignore_case=True
        )

    assert statuses(results) == {
        "Data.txt": ("delete", "extraneous", "skipped"),
        "data.txt": ("none", "unchanged", ""),
        "extra.txt": ("delete", "extraneous", "done"),
    }
    assert results[0].message == (
        "Not deleted, since the name differs only in case from the local file 'data.txt', "
        "which the local folder cannot hold apart."
    )
    assert storage.deleted == [("b", "extra.txt")]


def test_where_case_is_ignored_a_dry_run_shows_the_kept_object_as_skipped(
    folder, storage: FakeStorage
):
    write(folder, "data.txt", b"d")
    storage.put("b", "data.txt", b"d")
    storage.put("b", "Data.txt", b"other")
    storage.put("b", "extra.txt", b"e")

    with pytest.warns(SyncWarning, match="differs only in case from a local file"):
        results = sync_to_bucket(
            folder, "b", storage, SyncOptions(delete=True, dry_run=True), ignore_case=True
        )

    assert statuses(results) == {
        "Data.txt": ("delete", "extraneous", "skipped"),
        "data.txt": ("none", "unchanged", ""),
        "extra.txt": ("delete", "extraneous", "planned"),
    }
    assert storage.deleted == []


def test_where_case_is_ignored_an_object_named_like_an_excluded_local_file_is_not_deleted(
    folder, storage: FakeStorage
):
    # A push matches exclude patterns exactly, so the pattern leaves out the
    # local file but not the object, which the folder cannot hold all the same
    write(folder, "data.txt", b"local")
    write(folder, "other.txt", b"o")
    storage.put("b", "other.txt", b"o")
    storage.put("b", "Data.txt", b"remote")

    with pytest.warns(SyncWarning, match="differs only in case from a local file"):
        results = sync_to_bucket(
            folder,
            "b",
            storage,
            SyncOptions(delete=True, exclude=["data.txt"]),
            ignore_case=True,
        )

    assert statuses(results)["Data.txt"] == ("delete", "extraneous", "skipped")
    assert storage.deleted == []


def test_where_case_is_respected_an_object_named_like_a_local_file_is_deleted(
    folder, storage: FakeStorage
):
    write(folder, "data.txt", b"d")
    storage.put("b", "data.txt", b"d")
    storage.put("b", "Data.txt", b"other")

    results = sync_to_bucket(folder, "b", storage, SyncOptions(delete=True), ignore_case=False)

    assert statuses(results)["Data.txt"] == ("delete", "extraneous", "done")
    assert storage.deleted == [("b", "Data.txt")]


def test_failed_upload_is_retried_then_holds_back_deletions(folder, storage: FakeStorage):
    write(folder, "bad.txt", b"b")
    write(folder, "good.txt", b"g")
    storage.put("b", "extra.txt", b"e")
    storage.errors["bad.txt"] = ConnectionError("connection lost")
    waits = []

    results = sync_to_bucket(
        folder, "b", storage, SyncOptions(delete=True), attempts=3, sleep=waits.append
    )

    assert statuses(results) == {
        "bad.txt": ("upload", "new", "failed"),
        "extra.txt": ("delete", "extraneous", "skipped"),
        "good.txt": ("upload", "new", "done"),
    }
    assert results[0].message == "connection lost"
    assert results[1].message == "Not deleted, since a file failed to upload."
    assert storage.upload_attempts["bad.txt"] == 3
    assert waits == [1.0, 2.0]
    assert storage.deleted == []


def test_error_that_is_not_transient_is_not_retried(folder, storage: FakeStorage):
    write(folder, "bad.txt", b"b")
    storage.errors["bad.txt"] = ValueError("malformed")

    results = sync_to_bucket(folder, "b", storage, **NO_WAIT)

    assert results[0].status == "failed"
    assert storage.upload_attempts["bad.txt"] == 1


def test_by_checksum_uploads_changed_content_only(folder, storage: FakeStorage):
    write(folder, "edited.txt", b"abd")
    write(folder, "same.txt", b"xyz")
    write(folder, "no-remote-hash.txt", b"qqq")
    storage.put("b", "edited.txt", b"abc")
    storage.put("b", "same.txt", b"xyz")
    storage.put("b", "no-remote-hash.txt", b"ppp", hash=None)
    hashed = []

    def md5(path):
        hashed.append(path.name)
        from ebrains_bucket_sync.local import compute_md5

        return compute_md5(path)

    results = sync_to_bucket(
        folder, "b", storage, SyncOptions(comparison="Checksum"), md5=md5, **NO_WAIT
    )

    assert statuses(results) == {
        "edited.txt": ("upload", "checksum", "done"),
        "no-remote-hash.txt": ("none", "unchanged", ""),
        "same.txt": ("none", "unchanged", ""),
    }
    assert sorted(hashed) == ["edited.txt", "same.txt"]


def test_warns_when_the_listing_has_no_times(folder, storage: FakeStorage):
    write(folder, "a.txt", b"a")
    storage.put("b", "a.txt", b"x", last_modified=None)

    with pytest.warns(SyncWarning, match="no modification times"):
        results = sync_to_bucket(folder, "b", storage, **NO_WAIT)

    assert statuses(results)["a.txt"] == ("none", "unchanged", "")


def test_reports_events_in_order(folder, storage: FakeStorage):
    write(folder, "a.txt", b"a")
    write(folder, "b.txt", b"b")
    storage.put("b", "extra.txt", b"e")
    events: list[SyncEvent] = []

    sync_to_bucket(
        folder,
        "b",
        storage,
        SyncOptions(delete=True, workers=1),
        on_event=events.append,
        **NO_WAIT,
    )

    assert [(e.kind, e.path, e.index, e.total) for e in events] == [
        ("listing", "", 0, 0),
        ("planned", "", 0, 0),
        ("upload", "a.txt", 1, 2),
        ("uploaded", "a.txt", 1, 2),
        ("upload", "b.txt", 2, 2),
        ("uploaded", "b.txt", 2, 2),
        ("delete", "extra.txt", 1, 1),
        ("deleted", "extra.txt", 1, 1),
        ("finished", "", 0, 0),
    ]
    assert len(events[1].results) == 3
    assert all(r.status == "done" for r in events[-1].results)


def test_uploads_with_several_workers(folder, storage: FakeStorage):
    for i in range(20):
        write(folder, f"f{i:02d}.txt", bytes([i]))

    results = sync_to_bucket(folder, "b", storage, SyncOptions(workers=5), **NO_WAIT)

    assert all(r.status == "done" for r in results)
    assert len(storage.uploaded) == 20


def test_missing_folder_is_an_error(tmp_path, storage: FakeStorage):
    with pytest.raises(NotADirectoryError):
        sync_to_bucket(tmp_path / "nope", "b", storage)


def test_options_are_validated():
    with pytest.raises(ValueError):
        SyncOptions(comparison="Hash")
    with pytest.raises(ValueError):
        SyncOptions(max_delete=-1)
    with pytest.raises(ValueError):
        SyncOptions(workers=0)
    assert SyncOptions().max_delete == math.inf


@pytest.mark.parametrize(
    ("error_text", "message"),
    [
        pytest.param(
            "403 Client Error: Forbidden for url: https://rgw.example/b/x.txt?X-Amz-Algorithm="
            "AWS4-HMAC-SHA256&X-Amz-Credential=KEY%2F20261008&X-Amz-Signature=abc123",
            "403 Client Error: Forbidden for url: https://rgw.example/b/x.txt",
            id="http-error",
        ),
        pytest.param(
            "HTTPSConnectionPool(host='rgw.example', port=443): Max retries exceeded with url: "
            "/b/x.txt?X-Amz-Expires=10&X-Amz-Signature=abc123 (Caused by ConnectTimeoutError())",
            "HTTPSConnectionPool(host='rgw.example', port=443): Max retries exceeded with url: "
            "/b/x.txt (Caused by ConnectTimeoutError())",
            id="connection-error",
        ),
        pytest.param(
            "[Errno 2] No such file or directory: 'what?signal.txt'",
            "[Errno 2] No such file or directory: 'what?signal.txt'",
            id="name-with-question-mark",
        ),
    ],
)
def test_failure_messages_leave_out_url_signatures(folder, storage, error_text, message):
    write(folder, "bad.txt", b"b")
    storage.errors["bad.txt"] = ConnectionError(error_text)
    events = []

    results = sync_to_bucket(
        folder, "b", storage, on_event=events.append, attempts=1, sleep=lambda seconds: None
    )

    assert [r.message for r in results] == [message]
    assert [e.message for e in events if e.kind == "upload_failed"] == [message]


# ---------------------------------------------------------------- download_object


def part_files(folder):
    return sorted(p.name for p in folder.rglob(f"*{DOWNLOAD_PART_SUFFIX}"))


def test_download_object_replaces_the_target_once_complete(folder, storage: FakeStorage):
    storage.put("b", "results/sub/a.dat", b"xyz")
    target = folder / "sub" / "a.dat"
    progress = []

    download_object(
        storage,
        "b",
        "results/sub/a.dat",
        target,
        expected_bytes=3,
        modified_time=utc(2024, 6, 1, 12),
        on_progress=lambda received, total: progress.append((received, total)),
    )

    assert target.read_bytes() == b"xyz"
    assert target.stat().st_mtime == utc(2024, 6, 1, 12).timestamp()
    assert progress == [(3, 3)]
    assert part_files(folder) == []


def test_download_object_of_another_size_leaves_the_target(folder, storage: FakeStorage):
    storage.put("b", "a.dat", b"xyzzy")
    target = write(folder, "a.dat", b"old")

    with pytest.raises(SizeMismatchError, match="has 5 bytes, where the object has 3"):
        download_object(storage, "b", "a.dat", target, expected_bytes=3)

    assert target.read_bytes() == b"old"
    assert part_files(folder) == []


def test_failed_download_leaves_the_target(folder, storage: FakeStorage):
    storage.put("b", "a.dat", b"xyz")
    storage.errors["a.dat"] = ConnectionError("lost")
    target = write(folder, "a.dat", b"")

    with pytest.raises(ConnectionError):
        download_object(storage, "b", "a.dat", target)

    assert target.read_bytes() == b""
    assert part_files(folder) == []


def test_download_object_replaces_a_file_that_still_is_as_it_was_judged(folder, storage):
    storage.put("b", "a.dat", b"xyz")
    target = write(folder, "a.dat", b"")

    download_object(storage, "b", "a.dat", target, judged_file=local_file_entry(folder, "a.dat"))
    download_object(storage, "b", "a.dat", folder / "new.dat", judged_file=None)

    assert target.read_bytes() == b"xyz"
    assert (folder / "new.dat").read_bytes() == b"xyz"


def test_download_object_discards_the_download_of_a_file_changed_meanwhile(folder, storage):
    storage.put("b", "a.dat", b"xyz")
    target = write(folder, "a.dat", b"")
    judged = local_file_entry(folder, "a.dat")
    write(folder, "a.dat", b"edited by hand")
    write(folder, "appeared.dat", b"new")

    with pytest.raises(LocalFileChanged, match="changed while the object was downloaded"):
        download_object(storage, "b", "a.dat", target, judged_file=judged)
    with pytest.raises(LocalFileChanged):
        download_object(storage, "b", "a.dat", folder / "appeared.dat", judged_file=None)

    assert target.read_bytes() == b"edited by hand"
    assert (folder / "appeared.dat").read_bytes() == b"new"
    assert part_files(folder) == []


@needs_permissions
def test_download_object_gives_a_new_file_the_mode_of_a_new_file(folder, storage, monkeypatch):
    # mkstemp makes a file readable to its owner only, which would leave
    # a file pulled into a shared folder unreadable to the group
    monkeypatch.setattr(local_module, "_UMASK", 0o027)
    storage.put("b", "a.dat", b"xyz")

    download_object(storage, "b", "a.dat", folder / "a.dat")

    assert oct(os.stat(folder / "a.dat").st_mode & 0o777) == oct(0o640)


@needs_permissions
def test_download_object_keeps_the_mode_of_the_file_it_replaces(folder, storage):
    storage.put("b", "a.dat", b"xyz")
    target = write(folder, "a.dat", b"")
    os.chmod(target, 0o604)

    download_object(storage, "b", "a.dat", target)

    assert target.read_bytes() == b"xyz"
    assert oct(target.stat().st_mode & 0o777) == oct(0o604)


def test_download_object_without_a_known_size_or_time_keeps_the_time_of_the_download(
    folder, storage: FakeStorage
):
    storage.put("b", "a.dat", b"xyz")
    target = folder / "a.dat"
    before = time.time() - 1

    download_object(storage, "b", "a.dat", target)

    assert target.read_bytes() == b"xyz"
    assert target.stat().st_mtime >= before


@pytest.fixture(params=["to_bucket", "from_bucket"])
def sync(request, folder):
    """A dry run of bucket "b" in each direction, called with the storage, on_event and prefix."""

    def run(storage, on_event, prefix=""):
        options = SyncOptions(prefix=prefix, dry_run=True)
        if request.param == "to_bucket":
            sync_to_bucket(folder, "b", storage, options, on_event=on_event)
        else:
            sync_from_bucket("b", folder, storage, options, on_event=on_event)

    return run


def listing_events(events):
    """The (index, total) of the listing events, which must all come before the plan."""
    kinds = [event.kind for event in events]
    assert kinds == ["listing"] * (len(kinds) - 1) + ["planned"]
    return [(event.index, event.total) for event in events[:-1]]


def test_reports_the_listing_before_the_plan(sync):
    storage = CountingStorage()
    for name in ("a.txt", "results/b.txt", "results/c.txt"):
        storage.put("b", name, b"x")

    whole_bucket, folder_of_bucket = [], []
    sync(storage, whole_bucket.append)
    sync(storage, folder_of_bucket.append, prefix="results")

    # The last object is counted once, although the storage reports it
    # again at the end of the listing
    assert listing_events(whole_bucket) == [(0, 0), (1, 3), (2, 3), (3, 3)]
    assert listing_events(folder_of_bucket) == [(0, 0), (1, 3), (2, 3)]


def test_reports_the_listing_before_the_first_request(sync, monkeypatch):
    storage = CountingStorage()
    events = []
    kinds_at_count = []

    def count(bucket):
        kinds_at_count.extend(event.kind for event in events)
        return 0

    monkeypatch.setattr(storage, "object_count", count)

    sync(storage, events.append)

    assert kinds_at_count == ["listing"]
    assert listing_events(events) == [(0, 0)]


def test_reports_the_start_of_a_listing_without_progress(sync, storage: FakeStorage):
    storage.put("b", "a.txt", b"a")
    events = []

    sync(storage, events.append)

    assert listing_events(events) == [(0, 0)]


def test_an_object_count_that_fails_does_not_stop_the_sync(sync, monkeypatch):
    storage = CountingStorage()
    storage.put("b", "a.txt", b"a")
    events = []

    def refuse(bucket):
        raise ClientHttpError(403, "Expected (200,), but got 403")

    monkeypatch.setattr(storage, "object_count", refuse)

    sync(storage, events.append)

    assert listing_events(events) == [(0, 0), (1, 0)]


@pytest.mark.parametrize(
    "error",
    [AuthError("The login was refused."), Unauthorized("Invalid token"), TokenExpired()],
    ids=["login", "unauthorized", "token_expired"],
)
def test_a_login_or_token_refused_at_the_object_count_stops_the_sync(sync, monkeypatch, error):
    storage = CountingStorage()

    def refuse(bucket):
        raise error

    monkeypatch.setattr(storage, "object_count", refuse)

    with pytest.raises(type(error)):
        sync(storage, lambda event: None)
    assert storage.listings == []


def test_reports_a_listing_that_starts_again(sync):
    storage = CountingStorage()
    for name in ("a.txt", "b.txt", "c.txt"):
        storage.put("b", name, b"x")
    storage.restart_after = 2
    events = []

    sync(storage, events.append)

    assert listing_events(events) == [(0, 0), (1, 3), (2, 3), (0, 0), (1, 3), (2, 3), (3, 3)]


def test_does_not_count_the_objects_without_a_handler(sync, monkeypatch):
    storage = CountingStorage()
    storage.put("b", "a.txt", b"a")
    counted = []
    monkeypatch.setattr(storage, "object_count", counted.append)

    sync(storage, None)

    assert counted == []
    assert storage.listings == [("b", "")]
