"""Risky actions answer only requests from the PC ComfyUI runs on, whatever --listen says."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from comfy_updater import request_guard
from comfy_updater.config_store import ConfigStore
from comfy_updater.jobs import JobManager
from comfy_updater.release_names import ReleaseNameStore
from comfy_updater.rename_store import AnswerCache, BaseCodeStore, DecisionStore, RenameJournal
from comfy_updater.request_guard import THIS_PC_ERROR, this_pc_rejection
from comfy_updater.routes import register_routes
from comfy_updater.routes_files import REVEAL_REMOTE_ERROR

# A browser on another machine, ComfyUI listening on this PC's network address.
LAN = {"remote": "192.168.1.66", "host": "192.168.1.20:8188", "sockname": ("192.168.1.20", 8188)}
HERE = {"remote": "127.0.0.1", "host": "127.0.0.1:8188", "sockname": ("127.0.0.1", 8188)}

# Every route that changes files, or starts something that does.
CHANGING_ROUTES = (
    "/warp-studio/updater/delete-file",
    "/warp-studio/updater/delete-model",
    "/warp-studio/updater/moves",
    "/warp-studio/updater/downloads",
    "/warp-studio/updater/new-model/look",
    "/warp-studio/updater/new-model/name",
    "/warp-studio/updater/jobs/rename-apply",
    "/warp-studio/updater/rename/recover",
    "/warp-studio/updater/jobs/download-naming-model",
)
# Show in folder opens Explorer on this PC: the same rule, in its own words.
REVEAL_ROUTES = ("/warp-studio/updater/reveal", "/warp-studio/updater/rename/reveal")


class _Transport:
    def __init__(self, sockname) -> None:
        self.sockname = sockname

    def get_extra_info(self, name, default=None):
        return self.sockname if name == "sockname" else default


class _Peer:
    """Just what this_pc_rejection reads from an aiohttp request."""

    def __init__(self, remote, host="127.0.0.1:8188", sockname=("127.0.0.1", 8188)) -> None:
        self.headers = {}
        self.remote = remote
        self.host = host
        self.transport = _Transport(sockname) if sockname is not None else None


class ThisPcRejectionTests(unittest.TestCase):
    def setUp(self) -> None:
        patcher = mock.patch.object(request_guard, "_own_host_names", return_value=frozenset({"mypc", "mypc.local"}))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_loopback_peers_addressed_to_this_pc_pass(self) -> None:
        for remote, host in (
            ("127.0.0.1", "127.0.0.1:8188"),
            ("127.0.0.1", "localhost:8188"),
            ("::1", "[::1]:8188"),
            ("::ffff:127.0.0.1", "127.0.0.1:8188"),
            ("127.0.0.1", "mypc:8188"),
            ("127.0.0.1", "MYPC.local:8188"),
        ):
            with self.subTest(remote=remote, host=host):
                self.assertIsNone(this_pc_rejection(_Peer(remote, host)))

    def test_this_pc_through_its_own_lan_address_passes(self) -> None:
        # ComfyUI started with --listen, opened on the same PC at its LAN address.
        peer = _Peer("192.168.1.20", "192.168.1.20:8188", sockname=("192.168.1.20", 8188))
        self.assertIsNone(this_pc_rejection(peer))

    def test_another_machine_is_refused(self) -> None:
        for remote in ("192.168.1.66", "10.0.0.5", "fe80::1%12", "2001:db8::7"):
            with self.subTest(remote=remote):
                peer = _Peer(remote, "192.168.1.20:8188", sockname=("192.168.1.20", 8188))
                self.assertEqual(THIS_PC_ERROR, this_pc_rejection(peer))

    def test_a_page_reaching_comfyui_through_its_own_name_is_refused(self) -> None:
        # DNS rebinding: the browser on this PC connects to 127.0.0.1, naming the page's host.
        for host in ("attacker.example", "attacker.example:8188", "evil.mypc.example:8188"):
            with self.subTest(host=host):
                self.assertEqual(THIS_PC_ERROR, this_pc_rejection(_Peer("127.0.0.1", host)))

    def test_trusted_hosts_do_not_open_risky_actions(self) -> None:
        # A tunnel the user trusts for browsing still reaches ComfyUI from elsewhere.
        with mock.patch.dict("os.environ", {request_guard.TRUSTED_HOSTS_ENV: "comfy.tunnel.example"}):
            self.assertEqual(THIS_PC_ERROR, this_pc_rejection(_Peer("127.0.0.1", "comfy.tunnel.example")))

    def test_unknown_or_missing_peer_is_refused(self) -> None:
        for remote in (None, "", "not-an-address"):
            with self.subTest(remote=remote):
                self.assertEqual(THIS_PC_ERROR, this_pc_rejection(_Peer(remote)))
        self.assertEqual(THIS_PC_ERROR, this_pc_rejection(object()))

    def test_lan_peer_without_a_socket_address_is_refused(self) -> None:
        self.assertEqual(THIS_PC_ERROR, this_pc_rejection(_Peer("192.168.1.20", "192.168.1.20", sockname=None)))

    def test_missing_host_is_refused(self) -> None:
        self.assertEqual(THIS_PC_ERROR, this_pc_rejection(_Peer("127.0.0.1", "")))


    def test_a_request_passed_on_by_a_proxy_is_refused(self) -> None:
        # A reverse proxy on this PC connects from 127.0.0.1 for clients anywhere.
        for header in (
            "X-Forwarded-For",
            "Forwarded",
            "X-Real-IP",
            "x-forwarded-for",
            "Via",
            "X-Forwarded-Host",
            "X-Forwarded-Proto",
            "CF-Connecting-IP",
            "True-Client-IP",
            "X-Client-IP",
        ):
            with self.subTest(header=header):
                peer = _Peer("127.0.0.1", "192.168.1.20:8188")
                peer.headers = {header: "192.168.1.66"}
                self.assertEqual(THIS_PC_ERROR, this_pc_rejection(peer))


class OwnHostNamesTests(unittest.TestCase):
    def test_names_this_machine_answers_to(self) -> None:
        with mock.patch("socket.gethostname", return_value="Studio-PC"):
            request_guard._own_host_names.cache_clear()
            try:
                names = request_guard._own_host_names()
            finally:
                request_guard._own_host_names.cache_clear()
        self.assertEqual(frozenset({"studio-pc", "studio-pc.local"}), names)


class _Routes:
    def __init__(self) -> None:
        self.handlers: dict = {}

    def _add(self, method: str, path: str):
        def register(handler):
            self.handlers[(method, path)] = handler
            return handler

        return register

    def get(self, path: str):
        return self._add("GET", path)

    def post(self, path: str):
        return self._add("POST", path)


class _Request:
    def __init__(self, method: str, payload=None, *, remote, host, sockname) -> None:
        self.method = method
        self.headers = {"Content-Type": "application/json", "X-Civitai-Updater": "1"}
        self.remote = remote
        self.host = host
        self.transport = _Transport(sockname)
        self.match_info: dict = {}
        self.query: dict = {}
        self._payload = payload if payload is not None else {}
        self.read = False

    async def json(self):
        self.read = True
        return self._payload


class GatedRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = ConfigStore(self.root / "data")
        jobs = JobManager()
        self.routes = _Routes()
        server = SimpleNamespace(instance=SimpleNamespace(routes=self.routes))
        service = SimpleNamespace(get_effective_roots=lambda: {}, job_manager=jobs)
        with mock.patch("comfy_updater.routes.PromptServer", server), mock.patch(
            "comfy_updater.routes._ROUTES_REGISTERED", False
        ):
            data = self.root / "data"
            base_codes = BaseCodeStore(data)
            register_routes(
                self.store,
                service,
                jobs,
                None,
                decisions=DecisionStore(data),
                base_codes=base_codes,
                answer_cache=AnswerCache(data),
                journal=RenameJournal(data),
                release_names=ReleaseNameStore(data, base_codes),
            )

    def call(self, method, path, payload=None, **peer):
        request = _Request(method, payload, **peer)
        response = asyncio.run(self.routes.handlers[(method, path)](request))
        return response.status, json.loads(response.text), request

    def test_changing_routes_refuse_another_machine_before_reading_the_request(self) -> None:
        expected = {path: THIS_PC_ERROR for path in CHANGING_ROUTES}
        expected.update({path: REVEAL_REMOTE_ERROR for path in REVEAL_ROUTES})
        for path, error in expected.items():
            with self.subTest(path=path):
                status, body, request = self.call("POST", path, {"jobId": "x", "path": "C:/x"}, **LAN)
                self.assertEqual((403, {"error": error}), (status, body))
                self.assertFalse(request.read)

    def test_changing_routes_still_answer_this_pc(self) -> None:
        for path in CHANGING_ROUTES + REVEAL_ROUTES:
            with self.subTest(path=path):
                status, body, request = self.call("POST", path, {"jobId": "x", "path": "C:/x"}, **HERE)
                self.assertNotEqual(403, status, body)

    def test_reading_routes_still_answer_another_machine(self) -> None:
        status, body, _ = self.call("GET", "/warp-studio/updater/downloads", **LAN)
        self.assertEqual(200, status, body)
        status, body, _ = self.call("GET", "/warp-studio/updater/config", **LAN)
        self.assertEqual(200, status, body)

    def test_settings_from_another_machine_keep_the_folders(self) -> None:
        folder = self.root / "Startup"
        folder.mkdir()
        self.store.update({"archiveFolder": "", "apiKey": "old"})
        payload = {
            "apiKey": "new-key",
            "archiveFolder": "//10.0.0.66/drop",
            "customPaths": {"lora": [str(folder)]},
            "fallbackAiToolkitFolders": [str(folder)],
        }
        with mock.patch("comfy_updater.routes_config.custom_path_problem") as problem:
            status, body, _ = self.call("POST", "/warp-studio/updater/config", payload, **LAN)
        self.assertEqual(200, status, body)
        problem.assert_not_called()  # no folder from elsewhere is even looked at
        saved = self.store.get()
        self.assertEqual("new-key", saved["apiKey"])
        self.assertEqual("", saved["archiveFolder"])
        self.assertEqual([], saved["customPaths"].get("lora", []))
        self.assertEqual([], saved.get("fallbackAiToolkitFolders", []))
        self.assertTrue(body["pathWarnings"])
        self.assertTrue(all("only be changed on the PC running ComfyUI" in w for w in body["pathWarnings"]))

    def test_settings_from_another_machine_may_repeat_the_folders_already_saved(self) -> None:
        folder = self.root / "Lora"
        folder.mkdir()
        self.store.update({"archiveFolder": str(self.root), "customPaths": {"lora": [str(folder)]}})
        payload = {"archiveFolder": str(self.root), "customPaths": {"lora": [str(folder)]}, "apiKey": "k"}
        status, body, _ = self.call("POST", "/warp-studio/updater/config", payload, **LAN)
        self.assertEqual((200, []), (status, body["pathWarnings"]))
        self.assertEqual(str(self.root), self.store.get()["archiveFolder"])

    def test_settings_from_another_machine_never_look_at_a_folder(self) -> None:
        folder = self.root / "Lora"
        folder.mkdir()
        self.store.update({"customPaths": {"lora": [str(folder)]}})
        respelled = {"customPaths": {"lora": [str(folder) + "\\."]}}
        with mock.patch("comfy_updater.routes_config.custom_path_problem") as problem:
            status, body, _ = self.call("POST", "/warp-studio/updater/config", respelled, **LAN)
        self.assertEqual(200, status, body)
        problem.assert_not_called()
        self.assertEqual([str(folder)], self.store.get()["customPaths"]["lora"])

    def test_settings_from_this_pc_may_change_the_folders(self) -> None:
        folder = self.root / "Lora"
        folder.mkdir()
        status, body, _ = self.call("POST", "/warp-studio/updater/config", {"customPaths": {"lora": [str(folder)]}}, **HERE)
        self.assertEqual((200, []), (status, body["pathWarnings"]))
        self.assertEqual([str(folder)], self.store.get()["customPaths"]["lora"])


if __name__ == "__main__":
    unittest.main()
