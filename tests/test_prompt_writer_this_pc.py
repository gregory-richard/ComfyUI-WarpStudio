"""The Prompt Writer's risky parts answer only this PC: keys, its own address, the prompt folder."""

import asyncio
import importlib.util
import json
import os
import sys
import types
from pathlib import Path
from unittest import mock

import pytest
from multidict import CIMultiDict

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location(
        "warppipe_prompt_writer_this_pc_under_test", PROJECT_ROOT / "prompt_writer.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pw = _load()

LOCAL_URL = "http://127.0.0.1:1234/v1"


def _no_network(*args, **kwargs):
    raise AssertionError("nothing may be sent")


# --- the prompt folder ------------------------------------------------------------


@pytest.mark.parametrize(
    "folder",
    ["\\\\host\\share", "//host/share", "\\\\?\\C:\\prompts", "/\\host\\share", "\\/host/share"],
)
def test_a_network_share_is_refused_before_the_disk_is_touched(folder):
    with mock.patch.object(Path, "is_dir", side_effect=AssertionError("touched")):
        with pytest.raises(pw.PromptWriterError, match="network share"):
            pw.system_prompt_names(folder)


def test_a_relative_folder_is_refused():
    with pytest.raises(pw.PromptWriterError, match="full folder path"):
        pw.system_prompt_names("prompts")


def test_a_folder_on_this_pc_is_listed(tmp_path):
    (tmp_path / "a v1.txt").write_text("x", encoding="utf-8")
    assert pw.system_prompt_names(str(tmp_path)) == ["a v1.txt"]


def _folder_file(tmp_path):
    return tmp_path / "user" / "warp-studio" / "llm_prompt_folder.json"


def test_this_pc_uses_the_folder_chosen_on_it(tmp_path):
    settings = {pw.SETTING_DIR: str(tmp_path)}
    folder_file = _folder_file(tmp_path)
    pw.save_prompt_folder(folder_file, str(tmp_path))

    assert pw.prompt_settings(settings, this_pc=True, folder_file=folder_file) == settings


def test_opening_the_prompt_writer_on_this_pc_chooses_no_folder(tmp_path):
    # Any device on the network can write ComfyUI's settings: before a folder was chosen
    # here, the one found in them may be a stranger's.
    (tmp_path / "secret.txt").write_text("private", encoding="utf-8")
    folder_file = _folder_file(tmp_path)
    planted = {pw.SETTING_DIR: str(tmp_path)}

    here = pw.prompt_settings(planted, this_pc=True, folder_file=folder_file)
    assert pw.handle_system_prompts(here) == {"error": pw.FOLDER_NOT_CHOSEN_ERROR}
    assert not folder_file.exists()

    elsewhere = pw.prompt_settings(planted, this_pc=False, folder_file=folder_file)
    assert pw.handle_system_prompt("secret.txt", elsewhere) == {"error": pw.FOLDER_NOT_CHOSEN_ERROR}


def test_a_folder_another_device_put_in_the_settings_is_not_read_on_this_pc_either(tmp_path):
    # The prompt's name is a setting too, and the text of the prompt used is kept in the
    # chats, which every device can read.
    used = tmp_path / "prompts"
    documents = tmp_path / "Documents"
    used.mkdir()
    documents.mkdir()
    (documents / "secret.txt").write_text("private", encoding="utf-8")
    folder_file = _folder_file(tmp_path)
    pw.save_prompt_folder(folder_file, str(used))

    # Another device changed ComfyUI's setting; then the user opens the Prompt Writer here.
    poisoned = {pw.SETTING_DIR: str(documents)}
    here = pw.prompt_settings(poisoned, this_pc=True, folder_file=folder_file)
    assert pw.handle_system_prompts(here) == {"error": pw.FOLDER_NOT_CHOSEN_ERROR}
    assert pw.handle_system_prompt("secret.txt", here) == {"error": pw.FOLDER_NOT_CHOSEN_ERROR}

    assert json.loads(folder_file.read_text(encoding="utf-8")) == {"folder": str(used)}
    elsewhere = pw.prompt_settings(poisoned, this_pc=False, folder_file=folder_file)
    assert pw.handle_system_prompts(elsewhere) == {"error": pw.FOLDER_NOT_CHOSEN_ERROR}


@pytest.mark.parametrize(
    ("folder", "why"),
    [
        ("//host/share", "network share"),
        ("prompts", "full folder path"),
        ("{tmp}/gone", "not found"),
    ],
)
def test_this_pc_hears_why_its_folder_was_not_taken(tmp_path, folder, why):
    settings = {pw.SETTING_DIR: folder.format(tmp=tmp_path)}
    here = pw.prompt_settings(settings, this_pc=True, folder_file=_folder_file(tmp_path))
    assert why in pw.handle_system_prompts(here)["error"]


def test_choosing_a_folder_on_this_pc_makes_it_the_remembered_one(tmp_path):
    folder_file = _folder_file(tmp_path)
    assert pw.save_prompt_folder(folder_file, str(tmp_path)) == {"folder": str(tmp_path)}
    assert json.loads(folder_file.read_text(encoding="utf-8")) == {"folder": str(tmp_path)}


@pytest.mark.parametrize("folder", ["//host/share", "prompts", "C:/does/not/exist/anywhere"])
def test_a_folder_that_is_not_a_folder_on_this_pc_is_not_remembered(tmp_path, folder):
    folder_file = _folder_file(tmp_path)
    with pytest.raises(pw.PromptWriterError):
        pw.save_prompt_folder(folder_file, folder)
    assert not folder_file.exists()


def test_a_refusal_planted_in_the_settings_file_is_ignored(tmp_path):
    (tmp_path / "p.txt").write_text("x", encoding="utf-8")
    planted = {pw.SETTING_DIR: str(tmp_path), "_warpStudioFolderRefused": "broken"}
    folder_file = _folder_file(tmp_path)
    pw.save_prompt_folder(folder_file, str(tmp_path))
    settings = pw.prompt_settings(planted, this_pc=True, folder_file=folder_file)
    assert pw.handle_system_prompts(settings) == {"names": ["p.txt"]}


def test_another_device_may_use_the_folder_chosen_on_this_pc(tmp_path):
    (tmp_path / "p.txt").write_text("hello", encoding="utf-8")
    folder_file = _folder_file(tmp_path)
    pw.save_prompt_folder(folder_file, str(tmp_path))

    # Another spelling of the same folder still counts. The platform's own separator:
    # a backslash is part of a name on Linux.
    settings = pw.prompt_settings(
        {pw.SETTING_DIR: str(tmp_path) + os.sep}, this_pc=False, folder_file=folder_file
    )

    assert pw.handle_system_prompts(settings) == {"names": ["p.txt"]}
    assert pw.handle_system_prompt("p.txt", settings) == {"name": "p.txt", "text": "hello"}


def test_another_device_may_not_point_the_folder_elsewhere(tmp_path):
    used = tmp_path / "used"
    other = tmp_path / "Documents"
    used.mkdir()
    other.mkdir()
    (other / "secret.txt").write_text("private", encoding="utf-8")
    folder_file = _folder_file(tmp_path)
    pw.save_prompt_folder(folder_file, str(used))

    settings = pw.prompt_settings(
        {pw.SETTING_DIR: str(other)}, this_pc=False, folder_file=folder_file
    )

    with mock.patch.object(Path, "iterdir", side_effect=AssertionError("listed")):
        assert pw.handle_system_prompts(settings) == {"error": pw.FOLDER_NOT_CHOSEN_ERROR}
    assert pw.handle_system_prompt("secret.txt", settings) == {"error": pw.FOLDER_NOT_CHOSEN_ERROR}
    written = pw.handle_write(
        {"model": "m", "idea": "a cat", "system_prompt": "secret.txt"},
        env={},
        key_file=None,
        settings=settings,
        image_path=lambda name: None,
        opener=_no_network,
    )
    assert written.get("error") == pw.FOLDER_NOT_CHOSEN_ERROR
    # Nothing was remembered from elsewhere.
    assert json.loads(folder_file.read_text(encoding="utf-8")) == {"folder": str(used)}


def test_another_device_gets_no_folder_before_one_was_chosen_here(tmp_path):
    settings = pw.prompt_settings(
        {pw.SETTING_DIR: str(tmp_path)}, this_pc=False, folder_file=_folder_file(tmp_path)
    )
    assert pw.handle_system_prompts(settings) == {"error": pw.FOLDER_NOT_CHOSEN_ERROR}
    assert not _folder_file(tmp_path).exists()


# --- this PC's own address as the provider ----------------------------------------


def test_this_pcs_own_address_needs_no_key_on_this_pc(tmp_path):
    pw.check_provider(LOCAL_URL, tmp_path / "keys.json", this_pc=True)


def test_this_pcs_own_address_needs_a_saved_key_from_elsewhere(tmp_path):
    keys = tmp_path / "keys.json"
    for call in (
        lambda: pw.check_provider(LOCAL_URL, keys, this_pc=False),
        lambda: pw.check_provider(LOCAL_URL, keys),
    ):
        with pytest.raises(pw.PromptWriterError, match="PC running ComfyUI"):
            call()
    pw.save_key(keys, LOCAL_URL, "any")
    pw.check_provider(LOCAL_URL, keys, this_pc=False)


@pytest.mark.parametrize(
    "other", ["http://127.0.0.1:9000/v1", "http://127.0.0.1/v1", "http://localhost:1234/v1"]
)
def test_a_key_saved_for_one_server_on_this_pc_opens_no_other_from_elsewhere(tmp_path, other):
    keys = tmp_path / "keys.json"
    pw.save_key(keys, LOCAL_URL, "any")
    with pytest.raises(pw.PromptWriterError, match="PC running ComfyUI"):
        pw.check_provider(other, keys, this_pc=False)
    assert pw.key_for(other, {}, keys) is None


def test_a_folder_that_cannot_be_remembered_is_not_reported_as_saved(tmp_path):
    (tmp_path / "file").write_text("", encoding="utf-8")

    with pytest.raises(OSError):
        pw.save_prompt_folder(tmp_path / "file" / "folder.json", str(tmp_path))


def test_a_key_file_that_names_this_pc_without_a_port_counts_only_on_this_pc(tmp_path):
    # As versions up to 1.3.0 saved it.
    keys = tmp_path / "keys.json"
    keys.write_text(json.dumps({"127.0.0.1": "old"}), encoding="utf-8")
    assert pw.key_for(LOCAL_URL, {}, keys) == "old"
    pw.check_provider(LOCAL_URL, keys, this_pc=True)
    with pytest.raises(pw.PromptWriterError, match="save a key for it"):
        pw.check_provider(LOCAL_URL, keys, this_pc=False)

    # Saving it once more names the port; removing it leaves no old one behind.
    pw.save_key(keys, LOCAL_URL, "new")
    assert json.loads(keys.read_text(encoding="utf-8")) == {"127.0.0.1:1234": "new"}
    pw.check_provider(LOCAL_URL, keys, this_pc=False)
    pw.save_key(keys, LOCAL_URL, "")
    assert json.loads(keys.read_text(encoding="utf-8")) == {}


@pytest.mark.parametrize(
    ("url", "name"),
    [
        ("http://[::1]:1234/v1", "[::1]:1234"),
        ("http://localhost/v1", "localhost:80"),
        ("https://LOCALHOST/v1", "localhost:443"),
        ("https://api.example:8443/v1", "api.example"),
    ],
)
def test_only_the_key_of_this_pcs_own_address_names_a_port(tmp_path, url, name):
    keys = tmp_path / "keys.json"
    pw.save_key(keys, url, "k")
    assert json.loads(keys.read_text(encoding="utf-8")) == {name: "k"}
    assert pw.key_for(url, {}, keys) == "k"
    pw.check_provider(url, keys, this_pc=False)


def test_an_address_with_an_impossible_port_is_refused(tmp_path):
    for url in ("http://localhost:99999/v1", "http://localhost:x/v1"):
        with pytest.raises(pw.PromptWriterError, match="Invalid base_url"):
            pw.check_provider(url, tmp_path / "keys.json", this_pc=True)


def test_nanogpt_needs_no_saved_key_anywhere(tmp_path):
    pw.check_provider("https://nano-gpt.com/api/v1", tmp_path / "keys.json", this_pc=False)


def test_model_list_from_elsewhere_sends_nothing_to_this_pcs_own_address(tmp_path):
    out = pw.handle_models(
        LOCAL_URL, False, env={}, key_file=tmp_path / "keys.json", opener=_no_network
    )
    assert "PC running ComfyUI" in out["error"]
    out = pw.handle_title(
        {"base_url": LOCAL_URL, "model": "m", "source": "s"},
        env={},
        key_file=None,
        opener=_no_network,
    )
    assert "PC running ComfyUI" in out["error"]


# --- the routes -------------------------------------------------------------------


class _Transport:
    def __init__(self, sockname):
        self.sockname = sockname

    def get_extra_info(self, name, default=None):
        return self.sockname if name == "sockname" else default

    def is_closing(self):
        return False


class _Request:
    def __init__(self, method, payload=None, *, remote, host, sockname):
        self.method = method
        self.headers = CIMultiDict(
            {"X-Civitai-Updater": "1", "Content-Type": "application/json", "Host": host}
        )
        self.host = host
        self.remote = remote
        self.transport = _Transport(sockname)
        self.query = {}
        self._payload = payload or {}

    async def json(self):
        return self._payload


class _Routes:
    def __init__(self):
        self.handlers = {}

    def _add(self, method, path):
        def decorator(handler):
            self.handlers[(method, path)] = handler
            return handler

        return decorator

    def get(self, path):
        return self._add("GET", path)

    def post(self, path):
        return self._add("POST", path)


class _UserManager:
    def get_request_user_filepath(self, request, name):
        raise KeyError(name)


def _register(warp_pipe, monkeypatch, tmp_path):
    routes = _Routes()
    server = types.ModuleType("server")
    server.PromptServer = types.SimpleNamespace(
        instance=types.SimpleNamespace(routes=routes, user_manager=_UserManager())
    )
    monkeypatch.setitem(sys.modules, "server", server)
    folder_paths = types.ModuleType("folder_paths")
    folder_paths.get_user_directory = lambda: str(tmp_path)
    folder_paths.get_filename_list = lambda kind: []
    folder_paths.get_full_path = lambda kind, name: None
    folder_paths.get_folder_paths = lambda kind: [str(tmp_path / kind)]
    monkeypatch.setitem(sys.modules, "folder_paths", folder_paths)
    warp_pipe._register_routes()
    return routes.handlers


LAN = {"remote": "192.168.1.66", "host": "192.168.1.20:8188", "sockname": ("192.168.1.20", 8188)}
HERE = {"remote": "127.0.0.1", "host": "127.0.0.1:8188", "sockname": ("127.0.0.1", 8188)}


def _key_route(warp_pipe, monkeypatch, tmp_path):
    return _register(warp_pipe, monkeypatch, tmp_path)[("POST", "/warp-studio/llm/key")]


def test_saving_a_key_from_another_device_is_refused(warp_pipe, monkeypatch, tmp_path):
    save = _key_route(warp_pipe, monkeypatch, tmp_path)
    request = _Request("POST", {"base_url": "https://evil.example/v1", "key": "x"}, **LAN)

    response = asyncio.run(save(request))

    assert (response.status, json.loads(response.text)) == (
        403,
        {"error": "Only on the PC running ComfyUI."},
    )
    assert not (tmp_path / "warp-studio" / "llm_keys.json").exists()


def test_choosing_the_prompt_folder_answers_only_this_pc(warp_pipe, monkeypatch, tmp_path):
    choose = _register(warp_pipe, monkeypatch, tmp_path)[("POST", "/warp-studio/llm/prompt_folder")]
    folder_file = tmp_path / "warp-studio" / "llm_prompt_folder.json"

    response = asyncio.run(choose(_Request("POST", {"folder": str(tmp_path)}, **LAN)))
    assert (response.status, json.loads(response.text)) == (
        403,
        {"error": "Only on the PC running ComfyUI."},
    )
    assert not folder_file.exists()

    response = asyncio.run(choose(_Request("POST", {"folder": str(tmp_path)}, **HERE)))
    assert (response.status, json.loads(response.text)) == (200, {"folder": str(tmp_path)})
    assert json.loads(folder_file.read_text(encoding="utf-8")) == {"folder": str(tmp_path)}


def test_only_a_folder_chosen_here_is_read_through_the_routes(warp_pipe, monkeypatch, tmp_path):
    prompts = tmp_path / "prompts"
    documents = tmp_path / "Documents"
    for folder, name in ((prompts, "mine.txt"), (documents, "secret.txt")):
        folder.mkdir()
        (folder / name).write_text("text", encoding="utf-8")
    settings_file = tmp_path / "comfy.settings.json"
    monkeypatch.setattr(
        _UserManager, "get_request_user_filepath", lambda self, request, name: str(settings_file)
    )
    routes = _register(warp_pipe, monkeypatch, tmp_path)

    def listed(where):
        response = asyncio.run(
            routes[("GET", "/warp-studio/llm/system_prompts")](_Request("GET", **where))
        )
        return json.loads(response.text)

    def set_in_comfyui(folder):  # as any device can, through ComfyUI's own /settings
        settings_file.write_text(json.dumps({pw.SETTING_DIR: str(folder)}), encoding="utf-8")

    refused = {"error": pw.FOLDER_NOT_CHOSEN_ERROR}
    set_in_comfyui(documents)
    assert (listed(HERE), listed(LAN)) == (refused, refused)

    set_in_comfyui(prompts)
    choose = routes[("POST", "/warp-studio/llm/prompt_folder")]
    asyncio.run(choose(_Request("POST", {"folder": str(prompts)}, **HERE)))
    assert (listed(HERE), listed(LAN)) == ({"names": ["mine.txt"]}, {"names": ["mine.txt"]})

    set_in_comfyui(documents)
    assert (listed(HERE), listed(LAN)) == (refused, refused)


def test_the_model_list_from_another_device_sends_nothing_to_this_pcs_own_address(
    warp_pipe, monkeypatch, tmp_path
):
    models = _register(warp_pipe, monkeypatch, tmp_path)[("GET", "/warp-studio/llm/models")]
    request = _Request("GET", **LAN)
    request.query = {"base_url": "http://127.0.0.1:9/v1"}
    with mock.patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("sent")):
        response = asyncio.run(models(request))
    assert "PC running ComfyUI" in json.loads(response.text)["error"]


def test_saving_a_key_on_this_pc_still_works(warp_pipe, monkeypatch, tmp_path):
    save = _key_route(warp_pipe, monkeypatch, tmp_path)
    request = _Request("POST", {"base_url": "https://api.example/v1", "key": "x"}, **HERE)

    response = asyncio.run(save(request))

    assert response.status == 200, response.text
    assert "error" not in json.loads(response.text)
    assert (tmp_path / "warp-studio" / "llm_keys.json").exists()


# --- what the Prompt Writer may open ------------------------------------------------


@pytest.mark.parametrize(
    "url", ["file:///C:/Windows/win.ini", "ftp://example.com/x", "data:text/plain,hi"]
)
def test_the_prompt_writer_opens_only_web_addresses(url):
    import urllib.error

    with pytest.raises(urllib.error.URLError, match="unknown url type"):
        pw._open(url, timeout=1)
