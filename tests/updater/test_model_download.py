from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

import requests

from comfy_updater import model_download
from comfy_updater.model_download import (
    API_KEY_MESSAGE,
    DownloadError,
    DownloadStopped,
    download_to,
    pick_file,
)

CIVITAI = "https://civitai.red/api/download/models/202"
STORAGE = "https://files.example-storage.net/glowV2.safetensors?sig=1"
BODY = b"new weights"
HASH = hashlib.sha256(BODY).hexdigest()
HASH_MESSAGE = "The downloaded file doesn't match Civitai's SHA-256. It was deleted."
EARLY_MESSAGE = "The download stopped early. Try again: it goes on where it stopped."
REAL_PAUSE = model_download._pause  # the tests below only write the waits down
NO_SHA_MESSAGE = "Civitai lists no SHA-256 for this file, so it can't be checked."


class FakeResponse:
    def __init__(self, status, headers=None, chunks=(), error_after=None, url=""):
        self.status_code = status
        self.headers = dict(headers or {})
        self.chunks = list(chunks)
        self.error_after = error_after
        self.url = url
        self.reason = "Reason"
        self.closed = False

    @property
    def ok(self):
        return 200 <= self.status_code < 400

    @property
    def is_redirect(self):
        return self.status_code in (301, 302, 303, 307, 308) and "Location" in self.headers

    def iter_content(self, chunk_size=1):
        for index, chunk in enumerate(self.chunks):
            if self.error_after is not None and index >= self.error_after:
                raise requests.ConnectionError("connection dropped")
            yield chunk

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


class FakeSession:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, headers=None, **kwargs):
        self.calls.append((url, dict(headers or {}), kwargs))
        response = self.routes[url]
        if isinstance(response, list):  # One answer per request, in order.
            response = response.pop(0)
        if isinstance(response, Exception):
            raise response
        response.url = url
        return response


class RedirectLoop:
    """Every Civitai hop answers with another redirect to Civitai."""

    def __getitem__(self, url):
        return FakeResponse(302, {"Location": CIVITAI})


def _ok(chunks=(BODY,), length=len(BODY), **extra):
    headers = {"Content-Length": str(length)} if length is not None else {}
    headers.update(extra)
    return FakeResponse(200, headers, chunks)


def _rest(start, chunks, size=len(BODY)):
    """The answer to a Range request: the file from ``start`` on."""
    headers = {"Content-Length": str(size - start), "Content-Range": f"bytes {start}-{size - 1}/{size}"}
    return FakeResponse(206, headers, chunks)


def _dropping(status=200, headers=None):
    """Sends the first four bytes, then the connection drops."""
    headers = {"Content-Length": str(len(BODY)), **(headers or {})}
    return FakeResponse(status, headers, [b"new ", b"weights"], error_after=1)


def _free_space(free, total=10**13):
    return mock.patch("shutil.disk_usage", return_value=mock.Mock(total=total, used=0, free=free))


class ModelDownloadTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        self.target = self.folder / "glowV2.safetensors"
        self.progress = []
        self.part = self.folder / "glowV2.safetensors.part"
        self.pauses = []
        patcher = mock.patch.object(
            model_download, "_pause", side_effect=lambda seconds, _stop: self.pauses.append(seconds)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_download(self, session, url=CIVITAI, sha=HASH, should_stop=None, on_progress=None, **kw):
        download_to(
            self.target,
            url,
            sha,
            session=session,
            api_key=kw.pop("api_key", "secret"),
            timeout=5,
            should_stop=should_stop or (lambda: False),
            on_progress=on_progress or (lambda done, total: self.progress.append((done, total))),
            **kw,
        )

    def assert_folder_empty(self):
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_downloads_through_a_part_file_and_checks_the_hash(self):
        session = FakeSession({CIVITAI: _ok([b"new ", b"weights"])})
        self.run_download(session)
        self.assertEqual(self.target.read_bytes(), BODY)
        self.assertEqual([p.name for p in self.folder.iterdir()], [self.target.name])
        self.assertEqual(self.progress[-1], (11, 11))
        for _url, _headers, kwargs in session.calls:
            self.assertIs(kwargs["stream"], True)
            self.assertIs(kwargs["allow_redirects"], False)

    def test_a_wrong_hash_deletes_the_part_file(self):
        session = FakeSession({CIVITAI: _ok()})
        with self.assertRaises(DownloadError) as ctx:
            self.run_download(session, sha="0" * 64)
        self.assertEqual(str(ctx.exception), HASH_MESSAGE)
        self.assert_folder_empty()

    def test_a_download_that_stays_short_keeps_its_part_file(self):
        session = FakeSession({CIVITAI: _ok(length=20)})
        with self.assertRaises(DownloadError) as ctx:
            self.run_download(session)
        self.assertEqual(str(ctx.exception), EARLY_MESSAGE)
        self.assertEqual(len(session.calls), model_download.RESUME_TRIES + 1)
        self.assertEqual(self.pauses, [2, 4, 8, 16, 30])
        self.assertFalse(self.target.exists())
        self.assertEqual(self.part.read_bytes(), BODY)

    def test_a_dropped_connection_goes_on_where_it_stopped(self):
        session = FakeSession({CIVITAI: [_dropping(), _rest(4, [b"weights"])]})
        self.run_download(session)
        self.assertEqual(self.target.read_bytes(), BODY)
        self.assertEqual([p.name for p in self.folder.iterdir()], [self.target.name])
        self.assertEqual([call[1].get("Range") for call in session.calls], [None, "bytes=4-"])
        self.assertEqual(self.progress, [(4, 11), (11, 11)])

    def test_a_server_that_ignores_the_range_starts_over(self):
        session = FakeSession({CIVITAI: [_dropping(), _ok()]})
        self.run_download(session)
        self.assertEqual(self.target.read_bytes(), BODY)
        self.assertEqual(self.progress, [(4, 11), (11, 11)])

    def test_an_answer_from_another_byte_starts_over(self):
        session = FakeSession({CIVITAI: [_dropping(), _rest(2, [b"w weights"]), _ok()]})
        self.run_download(session)
        self.assertEqual(self.target.read_bytes(), BODY)
        self.assertEqual([call[1].get("Range") for call in session.calls], [None, "bytes=4-", None])

    def test_the_resumed_request_keeps_the_key_from_the_storage_host(self):
        hop = lambda: FakeResponse(302, {"Location": STORAGE})  # noqa: E731
        session = FakeSession({CIVITAI: [hop(), hop()], STORAGE: [_dropping(), _rest(4, [b"weights"])]})
        self.run_download(session)
        url, headers, _kwargs = session.calls[-1]
        self.assertEqual((url, headers["Range"]), (STORAGE, "bytes=4-"))
        self.assertNotIn("Authorization", headers)
        self.assertEqual(self.target.read_bytes(), BODY)

    def test_a_busy_server_is_waited_for(self):
        session = FakeSession(
            {CIVITAI: [FakeResponse(429, {"Retry-After": "7"}), FakeResponse(503), _ok()]}
        )
        self.run_download(session)
        self.assertEqual(self.target.read_bytes(), BODY)
        self.assertEqual(self.pauses, [7, 4])

    def test_a_server_that_stays_busy_is_an_error(self):
        session = FakeSession({CIVITAI: FakeResponse(429)})
        with self.assertRaises(DownloadError) as ctx:
            self.run_download(session)
        self.assertEqual(str(ctx.exception), "The download failed (HTTP 429 Reason).")
        self.assertEqual(len(session.calls), model_download.RESUME_TRIES + 1)
        self.assert_folder_empty()

    def test_a_host_that_never_answers_is_an_error_at_once(self):
        session = FakeSession({CIVITAI: requests.ConnectionError("no route")})
        with self.assertRaises(DownloadError) as ctx:
            self.run_download(session)
        self.assertEqual(str(ctx.exception), "The download failed: no route")
        self.assertEqual((len(session.calls), self.pauses), (1, []))
        self.assert_folder_empty()

    def test_progress_resets_the_count_of_failures(self):
        tries = model_download.RESUME_TRIES * 2
        body = b"x" * tries + b"y"
        answers = [
            FakeResponse(206, {"Content-Range": f"bytes {n}-{tries}/{tries + 1}"}, [b"x", b"?"], error_after=1)
            for n in range(1, tries)
        ]
        first = FakeResponse(200, {"Content-Length": str(tries + 1)}, [b"x", b"?"], error_after=1)
        session = FakeSession({CIVITAI: [first, *answers, _rest(tries, [b"y"], size=tries + 1)]})
        with mock.patch.object(model_download, "RESUME_GAIN", 1):
            self.run_download(session, sha=hashlib.sha256(body).hexdigest())
        self.assertEqual(self.target.read_bytes(), body)

    def test_the_next_download_goes_on_from_the_part_file(self):
        self.part.write_bytes(b"new ")
        session = FakeSession({CIVITAI: _rest(4, [b"weights"])})
        with _free_space(7):  # Only the rest has to fit.
            self.run_download(session)
        self.assertEqual(session.calls[0][1]["Range"], "bytes=4-")
        self.assertEqual(self.target.read_bytes(), BODY)
        self.assertEqual([p.name for p in self.folder.iterdir()], [self.target.name])

    def test_a_part_file_that_is_already_whole_is_only_checked(self):
        self.part.write_bytes(BODY)
        session = FakeSession({CIVITAI: FakeResponse(416, {"Content-Range": f"bytes */{len(BODY)}"})})
        self.run_download(session)
        self.assertEqual(self.target.read_bytes(), BODY)
        self.assertEqual(len(session.calls), 1)

    def test_a_part_file_of_another_file_is_replaced(self):
        for junk, answers in (
            (b"junk", [_rest(4, [b"weights"]), _ok()]),  # shorter: only the hash tells
            (b"a longer old file", [FakeResponse(416, {"Content-Range": "bytes */11"}), _ok()]),
        ):
            with self.subTest(junk):
                self.target.unlink(missing_ok=True)
                self.part.write_bytes(junk)
                session = FakeSession({CIVITAI: answers})
                self.run_download(session)
                self.assertEqual(self.target.read_bytes(), BODY)
                self.assertNotIn("Range", session.calls[-1][1])
                self.assertFalse(self.part.exists())

    def test_a_refusal_keeps_the_part_file(self):
        self.part.write_bytes(b"new ")
        with self.assertRaises(DownloadError) as ctx:
            self.run_download(FakeSession({CIVITAI: FakeResponse(401)}))
        self.assertEqual(str(ctx.exception), API_KEY_MESSAGE)
        self.assertEqual(self.part.read_bytes(), b"new ")

    def test_a_drive_that_fails_deletes_the_part_file(self):
        with mock.patch.object(model_download.os, "fsync", side_effect=OSError(28, "full")):
            with self.assertRaises(OSError):
                self.run_download(FakeSession({CIVITAI: _ok()}))
        self.assert_folder_empty()

    def test_stop_ends_the_wait_between_two_tries(self):
        asked = []

        def should_stop():
            asked.append(1)
            return len(asked) > 2

        with mock.patch.object(model_download.time, "sleep") as sleep:
            with self.assertRaises(DownloadStopped):
                REAL_PAUSE(60, should_stop)
        self.assertEqual(sleep.call_count, 2)

    def test_stop_deletes_the_part_file(self):
        session = FakeSession({CIVITAI: _ok([b"new ", b"weights"])})
        with self.assertRaises(DownloadStopped):
            self.run_download(session, should_stop=lambda: len(self.progress) >= 1)
        self.assert_folder_empty()

    def test_an_existing_file_is_never_overwritten(self):
        self.target.write_bytes(b"mine")
        session = FakeSession({CIVITAI: _ok()})
        with self.assertRaises(FileExistsError):
            self.run_download(session)
        self.assertEqual(session.calls, [])
        self.assertEqual(self.target.read_bytes(), b"mine")

    def test_a_file_that_appears_meanwhile_is_not_overwritten(self):
        session = FakeSession({CIVITAI: _ok()})

        def appear(done, total):
            self.target.write_bytes(b"mine")

        with self.assertRaises(FileExistsError):
            self.run_download(session, on_progress=appear)
        self.assertEqual(self.target.read_bytes(), b"mine")
        self.assertEqual([p.name for p in self.folder.iterdir()], [self.target.name])

    def test_a_leftover_part_file_is_replaced(self):
        (self.folder / "glowV2.safetensors.part").write_bytes(b"old junk")
        session = FakeSession({CIVITAI: _ok()})
        self.run_download(session)
        self.assertEqual(self.target.read_bytes(), BODY)
        self.assertEqual([p.name for p in self.folder.iterdir()], [self.target.name])

    def test_the_key_goes_to_civitai_but_not_to_the_storage_host(self):
        session = FakeSession({CIVITAI: FakeResponse(307, {"Location": STORAGE}), STORAGE: _ok()})
        self.run_download(session)
        (_u1, first, _k1), (_u2, second, _k2) = session.calls
        self.assertEqual(first["Authorization"], "Bearer secret")
        self.assertNotIn("Authorization", second)
        self.assertIn("User-Agent", first)
        self.assertIn("User-Agent", second)

    def test_a_relative_redirect_stays_on_civitai_with_the_key(self):
        again = "https://civitai.red/api/download/models/202?file=1"
        session = FakeSession(
            {CIVITAI: FakeResponse(302, {"Location": "/api/download/models/202?file=1"}), again: _ok()}
        )
        self.run_download(session)
        self.assertEqual(session.calls[1][0], again)
        self.assertEqual(session.calls[1][1]["Authorization"], "Bearer secret")

    def test_redirects_to_plain_http_or_local_addresses_are_refused(self):
        for location in (
            "http://files.example-storage.net/x",
            "https://127.0.0.1/x",
            "https://localhost/x",
            "https://[::1]/x",
            "https://10.0.0.5/x",
            "https://192.168.1.2/x",
        ):
            with self.subTest(location=location):
                session = FakeSession({CIVITAI: FakeResponse(302, {"Location": location})})
                with self.assertRaises(DownloadError):
                    self.run_download(session)
                self.assertEqual(len(session.calls), 1)
                self.assert_folder_empty()

    def test_a_backslash_redirect_never_carries_the_key(self):
        evil = "https://evil.example\\@civitai.red/x"
        session = FakeSession(
            {CIVITAI: FakeResponse(302, {"Location": evil}), requests.Request("GET", evil).prepare().url: _ok()}
        )
        try:
            self.run_download(session)
        except DownloadError:
            pass
        for url, headers, _kwargs in session.calls[1:]:
            self.assertNotEqual(urlsplit(url).hostname, "civitai.red")
            self.assertNotIn("Authorization", headers)

    def test_userinfo_in_a_link_is_refused(self):
        session = FakeSession({})
        with self.assertRaises(DownloadError):
            self.run_download(session, url="https://evil.example\\@civitai.red/api/download/models/202")
        self.assertEqual(session.calls, [])

    def test_only_a_civitai_link_starts_a_download(self):
        session = FakeSession({})
        with self.assertRaises(DownloadError):
            self.run_download(session, url="https://example.com/x.safetensors")
        self.assertEqual(session.calls, [])

    def test_a_refusal_says_where_to_set_the_api_key(self):
        for response in (
            FakeResponse(401),
            FakeResponse(403),
            FakeResponse(200, {"Content-Type": "text/html; charset=utf-8"}, [b"<html>"]),
        ):
            with self.subTest(status=response.status_code):
                session = FakeSession({CIVITAI: response})
                with self.assertRaises(DownloadError) as ctx:
                    self.run_download(session)
                self.assertEqual(str(ctx.exception), API_KEY_MESSAGE)
                self.assertTrue(response.closed)

    def test_no_hash_means_no_download(self):
        session = FakeSession({CIVITAI: _ok()})
        with self.assertRaises(DownloadError) as ctx:
            self.run_download(session, sha="")
        self.assertEqual(str(ctx.exception), NO_SHA_MESSAGE)
        self.assertEqual(session.calls, [])

    def test_too_many_redirects_stop(self):
        session = FakeSession(RedirectLoop())
        with self.assertRaises(DownloadError) as ctx:
            self.run_download(session)
        self.assertEqual(str(ctx.exception), "Too many redirects.")

    def test_a_dropped_connection_is_a_download_error(self):
        # Every try starts over and drops at the same byte.
        session = FakeSession({CIVITAI: _dropping()})
        with self.assertRaises(DownloadError) as ctx:
            self.run_download(session)
        self.assertEqual(str(ctx.exception), EARLY_MESSAGE)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.part.read_bytes(), b"new ")

    def test_pick_file_by_hash_else_primary(self):
        fp16 = {"name": "a.safetensors", "primary": True, "type": "Model", "hashes": {"SHA256": "AA"}}
        fp32 = {"name": "b.safetensors", "type": "Model", "hashes": {"SHA256": "BB"}}
        version = {"files": [fp16, fp32]}
        self.assertIs(pick_file(version, "bb"), fp32)
        self.assertIs(pick_file(version), fp16)
        self.assertIsNone(pick_file(version, "cc"))

    def test_every_hop_asks_for_the_raw_bytes(self):
        session = FakeSession(
            {
                CIVITAI: FakeResponse(302, {"Location": STORAGE}),
                STORAGE: _ok(),
            }
        )
        self.run_download(session)
        self.assertEqual(len(session.calls), 2)
        for _url, headers, _kwargs in session.calls:
            self.assertEqual(headers["Accept-Encoding"], "identity")

    def test_a_locked_finished_file_is_retried(self):
        real_rename = os.rename
        attempts = []

        def flaky(src, dst):
            attempts.append(src)
            if len(attempts) < 3:
                raise PermissionError(32, "in use")
            return real_rename(src, dst)

        session = FakeSession({CIVITAI: _ok()})
        with mock.patch.object(model_download, "RENAME_DELAY", 0), mock.patch.object(
            model_download.os, "rename", side_effect=flaky
        ):
            self.run_download(session)
        self.assertEqual(len(attempts), 3)
        self.assertEqual(self.target.read_bytes(), BODY)
        self.assertEqual([p.name for p in self.folder.iterdir()], [self.target.name])

    def test_a_rename_that_keeps_failing_is_an_error(self):
        session = FakeSession({CIVITAI: _ok()})
        with mock.patch.object(model_download, "RENAME_DELAY", 0), mock.patch.object(
            model_download.os, "rename", side_effect=PermissionError(32, "in use")
        ) as rename:
            with self.assertRaises(DownloadError) as ctx:
                self.run_download(session)
        self.assertEqual(rename.call_count, model_download.RENAME_TRIES)
        self.assertTrue(
            str(ctx.exception).startswith("Could not move the finished download into place: ")
        )
        # The next try only has to check and rename it.
        self.assertEqual(self.part.read_bytes(), BODY)

    def test_a_locked_finished_file_is_waited_for_a_whole_minute(self):
        # A virus scanner reads a checkpoint of many GB for longer than a moment.
        self.assertGreaterEqual((model_download.RENAME_TRIES - 1) * model_download.RENAME_DELAY, 60)

    def test_stop_ends_the_wait_for_a_locked_finished_file(self):
        session = FakeSession({CIVITAI: _ok()})
        with mock.patch.object(model_download, "RENAME_DELAY", 0), mock.patch.object(
            model_download.os, "rename", side_effect=PermissionError(32, "in use")
        ) as rename:
            with self.assertRaises(DownloadStopped):
                self.run_download(session, should_stop=lambda: rename.call_count >= 2)
        self.assertEqual(rename.call_count, 2)
        self.assert_folder_empty()

    def test_the_file_is_flushed_to_the_drive_before_it_gets_its_name(self):
        part = self.folder / "glowV2.safetensors.part"
        seen = []

        def fsync(_fd):
            seen.append((part.read_bytes(), self.target.exists()))

        with mock.patch.object(model_download.os, "fsync", side_effect=fsync):
            self.run_download(FakeSession({CIVITAI: _ok([b"new ", b"weights"])}))
        self.assertEqual([(BODY, False)], seen)
        self.assertEqual(self.target.read_bytes(), BODY)

    def test_a_file_that_does_not_fit_is_refused_before_it_is_fetched(self):
        session = FakeSession({CIVITAI: _ok(length=5 * 1024**3)})
        with _free_space(2 * 1024**3), self.assertRaises(DownloadError) as ctx:
            self.run_download(session)
        self.assertEqual(
            "Not enough space for glowV2.safetensors: it needs 5.0 GB and the drive has 2.0 GB free.",
            str(ctx.exception),
        )
        self.assertEqual([], self.progress)
        self.assertTrue(session.routes[CIVITAI].closed)
        self.assert_folder_empty()

    def test_a_leftover_part_file_counts_as_free_space(self):
        (self.folder / "glowV2.safetensors.part").write_bytes(b"old junk")
        with _free_space(len(BODY) - 8):
            self.run_download(FakeSession({CIVITAI: _ok()}))
        self.assertEqual(self.target.read_bytes(), BODY)

    def test_a_drive_or_size_that_is_not_known_refuses_nothing(self):
        cases = {
            "the drive won't say": (mock.patch("shutil.disk_usage", side_effect=OSError("no")), len(BODY)),
            "a share that says 0 of 0": (_free_space(0, total=0), len(BODY)),
            "Civitai names no size": (_free_space(1), None),
        }
        for label, (space, length) in cases.items():
            with self.subTest(label), space:
                self.target.unlink(missing_ok=True)
                self.run_download(FakeSession({CIVITAI: _ok(length=length)}), expected_size=10**15)
                self.assertEqual(self.target.read_bytes(), BODY)

    def test_the_error_text_carries_no_signed_query(self):
        class Dropping(FakeSession):
            def get(self, url, headers=None, **kwargs):
                raise requests.ConnectionError(
                    "Max retries for https://files.example-storage.net/x?sig=SECRET (reset)"
                )

        with self.assertRaises(DownloadError) as ctx:
            self.run_download(Dropping({}))
        self.assertNotIn("SECRET", str(ctx.exception))
        self.assertNotIn("sig=", str(ctx.exception))
        self.assertIn("https://files.example-storage.net/x", str(ctx.exception))

    def test_the_error_text_carries_no_signed_query_after_a_bare_path(self):
        class Dropping(FakeSession):
            def get(self, url, headers=None, **kwargs):
                raise requests.ConnectionError(
                    "HTTPSConnectionPool(host='x', port=443): Max retries exceeded with url: "
                    "/file/a.safetensors?X-Amz-Credential=KEY&X-Amz-Signature=SECRET "
                    "(Caused by NameResolutionError('lookup failed'))"
                )

        with self.assertRaises(DownloadError) as ctx:
            self.run_download(Dropping({}))
        self.assertNotIn("SECRET", str(ctx.exception))
        self.assertNotIn("X-Amz", str(ctx.exception))
        self.assertIn("url: /file/a.safetensors (Caused by", str(ctx.exception))
        self.assert_folder_empty()


if __name__ == "__main__":
    unittest.main()
