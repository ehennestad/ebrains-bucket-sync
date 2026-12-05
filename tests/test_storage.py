"""DataProxyStorage against a stand-in for the ebrains_storage client."""

import os
import threading
import time
import warnings
from types import SimpleNamespace

import ebrains_storage.bucket
import pytest
import requests
from ebrains_storage.exceptions import ClientHttpError, TokenExpired, Unauthorized

import ebrains_bucket_sync
import ebrains_bucket_sync.storage as storage_module
from ebrains_bucket_sync import SyncOptions, sync_to_bucket
from ebrains_bucket_sync.storage import (
    DataProxyStorage,
    is_transient_error,
    request_error_message,
)

from .conftest import write


class RecordingTokens:
    def __init__(self):
        self.calls = []

    def access_token(self, *, force_refresh=False):
        self.calls.append(force_refresh)
        return f"token-{len(self.calls)}"


class FakeBucket:
    def __init__(self, client, name):
        self.client = client
        self.name = name
        self.uploads = []

    def upload(self, filelike, filename, **kwargs):
        self.uploads.append(
            (filelike if isinstance(filelike, str) else "<handle>", filename, kwargs)
        )


def listing_response(names, params):
    """What the listing endpoint answers a request with these parameters."""
    matching = [
        name
        for name in sorted(names)
        if name.startswith(params["prefix"] or "") and name > (params["marker"] or "")
    ]
    objects = [
        {
            "name": name,
            "bytes": 1,
            "last_modified": "2024-01-01T00:00:00",
            "hash": "h",
            "content_type": "t",
        }
        for name in matching[: params["limit"]]
    ]
    return SimpleNamespace(json=lambda: {"objects": objects})


class FakeClient:
    instances = []
    names = ["a.txt"]
    """Objects of every bucket."""

    def __init__(self, token):
        self.token = token
        self.deleted = []
        self.requests = []
        self.buckets = SimpleNamespace(get_bucket=lambda name: FakeBucket(self, name))
        FakeClient.instances.append(self)

    def delete(self, url, **kwargs):
        self.deleted.append(url)

    def get(self, url, **kwargs):
        self.requests.append((url, kwargs))
        if url.endswith("/stat"):
            return SimpleNamespace(json=lambda: {"objects_count": 42})
        if url == "/v1/buckets/b":
            return listing_response(self.names, kwargs["params"])
        return SimpleNamespace(json=lambda: {"url": "https://store.example/signed?sig=1"})


class FakeResponse:
    """What a session answers a streamed download with."""

    def __init__(self, content, length=True):
        self.content = content
        self.headers = {"Content-Length": str(len(content))} if length else {}

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        pass

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size):
        for start in range(0, len(self.content), chunk_size):
            yield self.content[start : start + chunk_size]


class FakeSession:
    def __init__(self, content, length=True):
        self.content = content
        self.length = length
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return FakeResponse(self.content, self.length)


@pytest.fixture(autouse=True)
def reset_clients():
    FakeClient.instances = []


def test_lists_objects_with_one_client_per_token():
    tokens = RecordingTokens()
    storage = DataProxyStorage(tokens, client_factory=FakeClient)

    objects = storage.list_objects("b", "")
    storage.list_objects("b", "")

    assert [(o.name, o.bytes, o.hash, o.content_type) for o in objects] == [("a.txt", 1, "h", "t")]
    assert tokens.calls == [False]
    assert len(FakeClient.instances) == 1


class ListingServer:
    """Answers the listing requests of its clients, with failures on request.

    failures holds, by marker (None for the first page), the errors that the
    requests for that page end with, in order, before one succeeds. What the
    clients raise is what the client of ebrains_storage raises: ClientHttpError
    for a status, TokenExpired for a token past its time, and the errors of
    requests.
    """

    def __init__(self, names, failures=None):
        self.names = names
        self.failures = failures or {}
        self.requests = []
        """(token, marker) of each request."""
        self.prefixes = set()

    def client(self, token):
        def get(url, **kwargs):
            assert url == "/v1/buckets/b"
            params = kwargs["params"]
            self.requests.append((token, params["marker"]))
            self.prefixes.add(params["prefix"])
            errors = self.failures.get(params["marker"])
            if errors:
                raise errors.pop(0)
            return self.answer(params)

        return SimpleNamespace(
            get=get, buckets=SimpleNamespace(get_bucket=lambda name: FakeBucket(None, name))
        )

    def answer(self, params):
        return listing_response(self.names, params)

    @property
    def markers(self):
        return [marker for _, marker in self.requests]


@pytest.fixture
def small_pages(monkeypatch):
    monkeypatch.setattr(storage_module, "LISTING_PAGE_SIZE", 2)


NAMES = ["a", "b", "c", "d", "e"]


def listing_storage(server, tokens=None, waits=None):
    return DataProxyStorage(
        tokens or RecordingTokens(),
        client_factory=server.client,
        sleep=(lambda seconds: None) if waits is None else waits.append,
    )


def test_listing_asks_for_the_pages_after_the_last_object(small_pages):
    server = ListingServer(NAMES)

    objects = listing_storage(server).list_objects("b", "")

    assert [o.name for o in objects] == NAMES
    assert server.markers == [None, "b", "d", "e"]
    assert server.prefixes == {None}


def test_listing_is_narrowed_to_the_prefix(small_pages):
    server = ListingServer(["a", "sub/1", "sub/2", "sub/3", "z"])

    objects = listing_storage(server).list_objects("b", "sub/")

    assert [o.name for o in objects] == ["sub/1", "sub/2", "sub/3"]
    assert server.prefixes == {"sub/"}


@pytest.mark.parametrize(
    "error",
    [
        ClientHttpError(504, "Expected (200,), but got 504"),
        requests.ConnectionError("lost"),
        requests.Timeout("timed out"),
    ],
)
def test_a_page_that_fails_once_is_requested_again(small_pages, error):
    server = ListingServer(NAMES, {"b": [error]})
    waits = []
    reported = []

    objects = listing_storage(server, waits=waits).list_objects(
        "b", "", on_progress=reported.append
    )

    assert [o.name for o in objects] == NAMES
    assert server.markers == [None, "b", "b", "d", "e"]
    assert waits == [1.0]
    assert reported == [5]


@pytest.mark.parametrize(
    ("make_error", "raised"),
    [
        (lambda: ClientHttpError(504, "Expected (200,), but got 504"), ClientHttpError),
        (lambda: requests.Timeout("timed out"), requests.RequestException),
    ],
)
def test_a_page_that_fails_on_every_attempt_ends_the_listing(small_pages, make_error, raised):
    last = make_error()
    server = ListingServer(NAMES, {"b": [make_error(), make_error(), last]})
    waits = []

    with pytest.raises(raised) as caught:
        listing_storage(server, waits=waits).list_objects("b", "")

    assert server.markers == [None, "b", "b", "b"]
    assert waits == [1.0, 2.0]
    assert 'listing of bucket "b" after object "b"' in str(caught.value)
    assert caught.value.__cause__ is last


def test_the_error_of_a_failed_page_keeps_its_status_for_the_user(small_pages):
    errors = [ClientHttpError(504, "Expected (200,), but got 504") for _ in range(3)]
    server = ListingServer(NAMES, {None: errors})

    with pytest.raises(ClientHttpError) as caught:
        listing_storage(server).list_objects("b", "")

    assert request_error_message(caught.value) == (
        "The Data Proxy answered HTTP 504: Expected (200,), but got 504 "
        '(listing of bucket "b" from the first object).'
    )


def test_a_refused_page_is_not_requested_again(small_pages):
    refusal = ClientHttpError(403, "Expected (200,), but got 403")
    server = ListingServer(NAMES, {"b": [refusal]})

    with pytest.raises(ClientHttpError) as caught:
        listing_storage(server).list_objects("b", "")

    assert caught.value is refusal
    assert server.markers == [None, "b"]


@pytest.mark.parametrize("error", [ClientHttpError(401, "refused"), TokenExpired()])
def test_a_token_refused_on_a_later_page_is_renewed_and_the_listing_goes_on(small_pages, error):
    server = ListingServer(NAMES, {"b": [error]})
    tokens = RecordingTokens()
    reported = []

    objects = listing_storage(server, tokens).list_objects("b", "", on_progress=reported.append)

    assert [o.name for o in objects] == NAMES
    assert tokens.calls == [False, True]
    assert server.requests == [
        ("token-1", None),
        ("token-1", "b"),
        ("token-2", "b"),
        ("token-2", "d"),
        ("token-2", "e"),
    ]
    assert reported == [5]


def test_the_token_is_renewed_each_time_it_expires_during_a_listing(small_pages):
    server = ListingServer(NAMES, {"b": [TokenExpired()], "d": [TokenExpired()]})
    tokens = RecordingTokens()

    objects = listing_storage(server, tokens).list_objects("b", "")

    assert [o.name for o in objects] == NAMES
    assert tokens.calls == [False, True, True]


def test_a_page_refused_with_a_renewed_token_too_is_unauthorized(small_pages):
    errors = [ClientHttpError(401, "refused"), ClientHttpError(401, "refused")]
    server = ListingServer(NAMES, {"b": errors})
    tokens = RecordingTokens()

    with pytest.raises(Unauthorized):
        listing_storage(server, tokens).list_objects("b", "")

    assert tokens.calls == [False, True]
    assert server.markers == [None, "b", "b"]


def test_a_page_that_fails_after_its_token_was_renewed_is_requested_again(small_pages):
    server = ListingServer(NAMES, {"b": [TokenExpired(), ClientHttpError(504, "late")]})
    tokens = RecordingTokens()

    objects = listing_storage(server, tokens).list_objects("b", "")

    assert [o.name for o in objects] == NAMES
    assert tokens.calls == [False, True]


def test_a_failed_lookup_of_the_bucket_is_sent_again():
    server = ListingServer(NAMES)
    errors = [ClientHttpError(504, "late")]

    def client_factory(token):
        client = server.client(token)

        def get_bucket(name):
            if errors:
                raise errors.pop()
            return FakeBucket(client, name)

        client.buckets.get_bucket = get_bucket
        return client

    storage = DataProxyStorage(
        RecordingTokens(), client_factory=client_factory, sleep=lambda seconds: None
    )

    assert [o.name for o in storage.list_objects("b", "")] == NAMES


def test_an_error_of_the_progress_callback_is_not_taken_for_a_failed_request(small_pages):
    # A window raises to stop the listing, whatever the class of its error
    server = ListingServer(NAMES)

    def stop(n_listed):
        raise ConnectionError("stopped")

    with pytest.raises(ConnectionError, match="stopped"):
        listing_storage(server).list_objects("b", "", on_progress=stop)

    assert server.markers == [None, "b", "d", "e"]


def test_a_listing_that_gives_an_object_twice_is_an_error(small_pages):
    # A marker that is not honoured would give the same page forever
    class SamePageServer(ListingServer):
        def answer(self, params):
            return super().answer({**params, "marker": None})

    server = SamePageServer(NAMES)

    with pytest.raises(RuntimeError, match='"a" twice'):
        listing_storage(server).list_objects("b", "")


def test_an_answer_without_objects_is_an_error_and_not_the_end_of_the_listing(small_pages):
    class IncompleteAnswerServer(ListingServer):
        def answer(self, params):
            if params["marker"] == "b":
                return SimpleNamespace(json=lambda: {})
            return super().answer(params)

    server = IncompleteAnswerServer(NAMES)

    with pytest.raises(RuntimeError, match='listing of bucket "b" after object "b"'):
        listing_storage(server).list_objects("b", "")

    assert server.markers == [None, "b"]


def test_a_failed_page_is_not_requested_again_with_one_attempt(small_pages):
    server = ListingServer(NAMES, {"b": [ClientHttpError(504, "late")]})
    storage = DataProxyStorage(RecordingTokens(), client_factory=server.client, attempts=1)

    with pytest.raises(ClientHttpError):
        storage.list_objects("b", "")

    assert server.markers == [None, "b"]


@pytest.mark.parametrize("attempts", [0, -1])
def test_attempts_below_one_are_refused(attempts):
    with pytest.raises(ValueError, match="attempts must be 1 or more"):
        DataProxyStorage(RecordingTokens(), attempts=attempts)


def test_token_is_renewed_once_when_parallel_uploads_are_refused(folder):
    workers = 4
    for k in range(workers):
        write(folder, f"f{k}.txt", b"x")
    # Every upload with the first token waits here until all workers hold
    # one, so they are all refused together, as when a token expires.
    refused_together = threading.Barrier(workers, timeout=5)
    renewals = []
    uploads = []

    class Tokens:
        def access_token(self, *, force_refresh=False):
            if force_refresh:
                renewals.append(threading.current_thread().name)
            return f"token-{len(renewals)}"

    class Bucket:
        def __init__(self, token):
            self.token = token

        def upload(self, filelike, filename, **kwargs):
            if self.token == "token-0":
                refused_together.wait()
                raise TokenExpired()
            uploads.append((self.token, filename))

    class Client:
        def __init__(self, token):
            self.buckets = SimpleNamespace(get_bucket=lambda name: Bucket(token))

        def get(self, url, **kwargs):
            return listing_response([], kwargs["params"])

    storage = DataProxyStorage(Tokens(), client_factory=Client)

    results = sync_to_bucket(folder, "b", storage, SyncOptions(workers=workers))

    assert len(renewals) == 1
    assert {(r.path, r.status) for r in results} == {(f"f{k}.txt", "done") for k in range(workers)}
    assert sorted(uploads) == [("token-1", f"f{k}.txt") for k in range(workers)]


def test_requests_of_the_client_get_the_timeout_unless_given_one(monkeypatch):
    # ebrains_storage lists a bucket and asks for signed URLs through its
    # client's session without a timeout, which would hang on a stalled
    # connection
    class Client:
        def __init__(self, token):
            self.session = requests.Session()

    sent = []
    monkeypatch.setattr(
        requests.Session, "request", lambda self, method, url, **kwargs: sent.append(kwargs)
    )
    storage = DataProxyStorage(RecordingTokens(), client_factory=Client, timeout=7)

    client = storage._current_client()
    client.session.request("GET", "https://data-proxy.example.org/v1/buckets/b")
    client.session.request("GET", "https://data-proxy.example.org/v1/buckets/b", timeout=1)

    assert [kwargs["timeout"] for kwargs in sent] == [7, 1]


def test_other_errors_are_not_retried_with_a_new_token():
    server = ListingServer(NAMES, {None: [ClientHttpError(500, "boom") for _ in range(3)]})
    tokens = RecordingTokens()

    with pytest.raises(ClientHttpError):
        listing_storage(server, tokens).list_objects("b", "")

    assert tokens.calls == [False]


def test_small_files_go_as_a_handle_and_large_files_by_path(folder, monkeypatch):
    monkeypatch.setattr(storage_module, "EBRAINS_STORAGE_MULTIPART_THRESHOLD", 2)
    small = write(folder, "small.bin", b"x")
    large = write(folder, "large.bin", b"xyz")
    storage = DataProxyStorage(RecordingTokens(), client_factory=FakeClient, timeout=7)

    storage.upload("b", "small.bin", small)
    storage.upload("b", "large.bin", large)

    bucket = storage._buckets["b"]
    assert bucket.uploads == [
        ("<handle>", "small.bin", {"timeout": 7}),
        (str(large), "large.bin", {"timeout": 7}),
    ]


class MultipartStore:
    """Stand-ins for what the Bucket of ebrains_storage sends a multipart upload through.

    client_requests holds the URL and the timeout of each request through
    the client, part_uploads those of each upload of a part, and completed
    the parts the upload was completed with. part_errors holds the error
    that an upload of a part ends with, by the number of that upload,
    counted from 1 over all uploads.
    """

    def __init__(self):
        self.client_requests = []
        self.part_uploads = []
        self.part_errors = {}
        self.completed = None

    def client(self, token):
        client = SimpleNamespace(put=self._put)
        client.buckets = SimpleNamespace(
            get_bucket=lambda name: ebrains_storage.bucket.Bucket(client, name)
        )
        return client

    def session(self):
        return SimpleNamespace(put=self._put_part)

    def _put(self, url, **kwargs):
        self.client_requests.append((url, kwargs.get("timeout")))
        if url.endswith("/multipart"):
            return SimpleNamespace(json=lambda: {"uploadId": "u"})
        if "json" in kwargs:
            self.completed = dict(kwargs["json"])
        return SimpleNamespace(json=lambda: {"url": "https://store.example/part"})

    def _put_part(self, url, **kwargs):
        self.part_uploads.append((url, kwargs.get("timeout")))
        error = self.part_errors.get(len(self.part_uploads))
        if error is not None:
            raise error
        return SimpleNamespace(raise_for_status=lambda: None, headers={"etag": '"e"'})


@pytest.fixture
def multipart_store(monkeypatch):
    """A MultipartStore below the Bucket of ebrains_storage itself, with parts of 2 bytes.

    The bucket is the one of the library, since the timeout has to pass
    through its upload to the requests of its multipart upload.
    """
    part_size = 2
    monkeypatch.setattr(storage_module, "EBRAINS_STORAGE_MULTIPART_THRESHOLD", part_size)
    monkeypatch.setattr(ebrains_storage.bucket, "EBRAINS_STORAGE_MULTIPART_THRESHOLD", part_size)
    monkeypatch.setattr(ebrains_storage.bucket, "EBRAINS_STORAGE_MULTIPART_CHUNK_SIZE", part_size)
    store = MultipartStore()
    monkeypatch.setattr(ebrains_storage.bucket, "requests", SimpleNamespace(Session=store.session))
    return store


def test_every_request_of_a_multipart_upload_gets_the_timeout(folder, multipart_store):
    large = write(folder, "large.bin", b"xyz")
    storage = DataProxyStorage(RecordingTokens(), client_factory=multipart_store.client, timeout=7)

    # multipart_upload names an argument it does not apply in a UserWarning
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        storage.upload("b", "large.bin", large)

    assert multipart_store.client_requests == [
        ("/v1/buckets/b/large.bin/multipart", 7),
        ("/v1/buckets/b/large.bin/multipart/u/1", 7),
        ("/v1/buckets/b/large.bin/multipart/u/2", 7),
        ("/v1/buckets/b/large.bin/multipart/u", 7),
    ]
    assert multipart_store.part_uploads == [
        ("https://store.example/part", 7),
        ("https://store.example/part", 7),
    ]


def test_a_part_upload_that_times_out_fails_the_upload_and_the_next_one_resumes(
    folder, multipart_store
):
    large = write(folder, "large.bin", b"xyz")
    manifest = storage_module.multipart_manifest_path(large)
    multipart_store.part_errors[2] = requests.ReadTimeout("The store did not answer.")
    storage = DataProxyStorage(RecordingTokens(), client_factory=multipart_store.client, timeout=7)

    with pytest.raises(requests.ReadTimeout) as raised:
        storage.upload("b", "large.bin", large)

    # The engine tries an upload again when its error is transient
    assert is_transient_error(raised.value)
    assert manifest.is_file()
    n_requests_of_first_upload = len(multipart_store.client_requests)

    storage.upload("b", "large.bin", large)

    # The second upload sends the part that failed under the id of the first,
    # and completes the upload with both parts
    assert multipart_store.client_requests[n_requests_of_first_upload:] == [
        ("/v1/buckets/b/large.bin/multipart/u/2", 7),
        ("/v1/buckets/b/large.bin/multipart/u", 7),
    ]
    assert multipart_store.completed == {"1": "e", "2": "e"}
    assert not manifest.exists()


def set_mtime(path, seconds_from_now):
    moment = time.time_ns() + int(seconds_from_now * 1e9)
    os.utime(path, ns=(moment, moment))


def upload_large(folder, monkeypatch, name="large.bin"):
    monkeypatch.setattr(storage_module, "EBRAINS_STORAGE_MULTIPART_THRESHOLD", 2)
    storage = DataProxyStorage(RecordingTokens(), client_factory=FakeClient)
    storage.upload("b", name, folder / name)
    return storage._buckets["b"]


def test_manifest_of_an_unchanged_file_is_kept_for_the_resume(folder, monkeypatch):
    large = write(folder, "large.bin", b"xyz")
    manifest = write(folder, "large.bin.multipart_manifest.json", b"{}")
    set_mtime(manifest, 60)  # written after the file last changed

    bucket = upload_large(folder, monkeypatch)

    assert manifest.exists()
    assert bucket.uploads[0][0] == str(large)


def test_manifest_of_a_file_changed_after_it_is_discarded(folder, monkeypatch):
    write(folder, "large.bin", b"xyz")
    manifest = write(folder, "large.bin.multipart_manifest.json", b"{}")
    set_mtime(manifest, -60)  # the file changed after the last part was recorded

    upload_large(folder, monkeypatch)

    assert not manifest.exists()


def test_manifest_of_an_upload_the_store_does_not_know_is_discarded(folder, monkeypatch):
    # The manifest names an upload of one object of one bucket. The same
    # file pushed to another bucket resumes with that upload and is refused.
    large = write(folder, "large.bin", b"xyz")
    manifest = write(folder, "large.bin.multipart_manifest.json", b'{"upload_id": "x"}')
    set_mtime(manifest, 60)
    attempts = []

    def upload(self, filelike, filename, **kwargs):
        attempts.append(manifest.exists())
        if manifest.exists():
            raise ClientHttpError(404, "Expected (200,), but got 404")
        self.uploads.append((filelike, filename, kwargs))

    monkeypatch.setattr(FakeBucket, "upload", upload)

    bucket = upload_large(folder, monkeypatch)

    assert attempts == [True, False]
    assert bucket.uploads == [(str(large), "large.bin", {"timeout": 120.0})]
    assert not manifest.exists()


def test_a_refused_upload_without_a_manifest_is_raised(folder, monkeypatch):
    # Without a manifest a 404 is the bucket's or the object's, not a stale resume
    write(folder, "large.bin", b"xyz")
    attempts = []

    def upload(self, filelike, filename, **kwargs):
        attempts.append(filename)
        raise ClientHttpError(404, "Expected (200,), but got 404")

    monkeypatch.setattr(FakeBucket, "upload", upload)

    with pytest.raises(ClientHttpError):
        upload_large(folder, monkeypatch)

    assert attempts == ["large.bin"]


@pytest.mark.skipif(os.name == "nt", reason="Windows has no change time to detect this with.")
def test_manifest_of_a_file_replaced_with_an_older_time_is_discarded(folder, monkeypatch):
    manifest = write(folder, "large.bin.multipart_manifest.json", b"{}")
    set_mtime(manifest, -60)
    # A copy that keeps the time of its original, as cp -p does: the file
    # looks older than the manifest, but its change time is now.
    large = write(folder, "large.bin", b"abc")
    set_mtime(large, -3600)

    upload_large(folder, monkeypatch)

    assert not manifest.exists()


@pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="Needs a folder the user cannot write to, which Windows and root do not give.",
)
def test_large_file_in_a_read_only_folder_goes_as_a_handle(folder, monkeypatch):
    large = write(folder, "large.bin", b"xyz")
    folder.chmod(0o555)
    try:
        bucket = upload_large(folder, monkeypatch)
    finally:
        folder.chmod(0o755)

    assert bucket.uploads[0][:2] == ("<handle>", "large.bin")
    assert sorted(path.name for path in folder.iterdir()) == [large.name]


def test_delete_uses_the_bucket_api_path():
    storage = DataProxyStorage(RecordingTokens(), client_factory=FakeClient)

    storage.delete_object("b", "sub/a.txt")

    assert FakeClient.instances[0].deleted == ["/v1/buckets/b/sub/a.txt"]


@pytest.mark.parametrize(
    ("object_name", "url_path"),
    [
        ("sub/run#2.csv", "sub/run%232.csv"),
        ("what?.txt", "what%3F.txt"),
        ("50%25done.txt", "50%2525done.txt"),
        ("a b+c.txt", "a%20b%2Bc.txt"),
        ("ø.txt", "%C3%B8.txt"),
    ],
)
def test_object_names_are_encoded_in_urls(folder, monkeypatch, object_name, url_path):
    monkeypatch.setattr(storage_module, "EBRAINS_STORAGE_MULTIPART_THRESHOLD", 2)
    small = write(folder, "small.bin", b"x")
    large = write(folder, "large.bin", b"xyz")
    storage = DataProxyStorage(RecordingTokens(), client_factory=FakeClient)

    storage.upload("b", object_name, small)
    storage.upload("b", object_name, large)
    storage.delete_object("b", object_name)

    assert [name for _, name, _ in storage._buckets["b"].uploads] == [url_path, url_path]
    assert FakeClient.instances[0].deleted == [f"/v1/buckets/b/{url_path}"]


def test_transient_errors():
    assert is_transient_error(ConnectionError())
    assert is_transient_error(ClientHttpError(503, "busy"))
    assert not is_transient_error(ClientHttpError(404, "gone"))
    assert not is_transient_error(ValueError())


def test_listing_reports_progress_at_the_step_and_at_the_end(monkeypatch):
    storage = DataProxyStorage(RecordingTokens(), client_factory=FakeClient)
    reported = []

    storage.list_objects("b", "", on_progress=reported.append)
    assert reported == [1]

    monkeypatch.setattr(storage_module, "LISTING_PROGRESS_STEP", 1)
    reported.clear()
    storage.list_objects("b", "", on_progress=reported.append)
    assert reported == [1, 1]


def test_object_count_comes_from_the_stat_record():
    storage = DataProxyStorage(RecordingTokens(), client_factory=FakeClient, timeout=7)

    assert storage.object_count("b") == 42
    assert FakeClient.instances[0].requests == [("/v1/buckets/b/stat", {"timeout": 7})]


def test_download_url_is_asked_for_without_a_redirect():
    storage = DataProxyStorage(RecordingTokens(), client_factory=FakeClient, timeout=7)

    url = storage.get_download_url("b", "sub/run#2.csv")

    assert url == "https://store.example/signed?sig=1"
    assert FakeClient.instances[0].requests == [
        ("/v1/buckets/b/sub/run%232.csv", {"params": {"redirect": "false"}, "timeout": 7})
    ]


def test_download_streams_the_object_into_the_file(folder, monkeypatch):
    monkeypatch.setattr(storage_module, "DOWNLOAD_CHUNK_SIZE", 2)
    session = FakeSession(b"abcde")
    storage = DataProxyStorage(
        RecordingTokens(), client_factory=FakeClient, session=session, timeout=7
    )
    progress = []

    storage.download(
        "b", "a.dat", folder / "a.dat", on_progress=lambda *args: progress.append(args)
    )

    assert (folder / "a.dat").read_bytes() == b"abcde"
    assert progress == [(2, 5), (4, 5), (5, 5)]
    assert session.calls == [("https://store.example/signed?sig=1", {"stream": True, "timeout": 7})]


def test_download_without_a_content_length_reports_no_total(folder):
    session = FakeSession(b"abc", length=False)
    storage = DataProxyStorage(RecordingTokens(), client_factory=FakeClient, session=session)
    progress = []

    storage.download(
        "b", "a.dat", folder / "a.dat", on_progress=lambda *args: progress.append(args)
    )

    assert progress == [(3, None)]


@pytest.mark.parametrize("module", [ebrains_bucket_sync, storage_module])
def test_the_former_name_of_the_storage_gives_the_class_with_a_warning(module):
    with pytest.warns(DeprecationWarning, match="Use DataProxyStorage") as caught:
        former = module.EbrainsDriveStorage

    assert former is DataProxyStorage
    # The warning names the code that used the former name, not the module that holds it
    assert caught[0].filename == __file__


@pytest.mark.parametrize("module", [ebrains_bucket_sync, storage_module])
def test_a_name_that_a_module_lacks_is_an_attribute_error(module):
    with pytest.raises(AttributeError, match="has no attribute 'missing'"):
        _ = module.missing
