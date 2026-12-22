"""Name models with an AI ComfyUI can't run itself: a server on this PC, or llama.cpp.

``namingModel`` is then ``@server`` (LM Studio, Ollama, any OpenAI-compatible server the
user runs) or ``@llama.cpp`` (Warp Studio starts llama-server and stops it again). The
asking still happens in ComfyUI's queue, inside the hidden node of ``node_info``, so it
takes turns with the user's workflows instead of fighting them for the graphics card.

The node gets no address and no path: it reads them from the updater's own settings,
which only a browser on this PC can change. A shared workflow can't point it anywhere.
"""

from __future__ import annotations

import atexit
import http.client
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
import time
from typing import Callable, Optional
from urllib.parse import urlsplit

from .comfy_queue import CLIENT_ID, LOCAL_AI_NODE, ComfyTextGenerator, NamingModelError

SERVER = "@server"
LLAMA = "@llama.cpp"
KINDS = (SERVER, LLAMA)
DEFAULT_SERVER_URL = "http://127.0.0.1:1234/v1"

_LOCAL_HOSTS = {"localhost": "127.0.0.1", "127.0.0.1": "127.0.0.1", "::1": "::1"}
_PROGRAM_NAMES = {"llama-server", "llama-server.exe"}
_MODELS_TIMEOUT = 10
_ANSWER_TIMEOUT = 300
_LOAD_TIMEOUT = 600
_POLL = 0.2
_LINGER = 30.0  # how long llama-server stays loaded for the next naming job
_CONTEXT = 16384  # the rules, three models' descriptions and the answer
# A model that thinks although it is asked not to needs room before its answer.
_THINKING_ROOM = 1500
_NO_THINKING = {"chat_template_kwargs": {"enable_thinking": False}, "reasoning_effort": "none"}


class LocalAIError(RuntimeError):
    """The server or llama.cpp can't be used, or failed; the message is for the user."""


# --- the settings ------------------------------------------------------------------


def parse_address(url: str) -> tuple[str, int, str]:
    """Host, port and base path of a server on this PC. Anything else is refused.

    The names of the user's models are in the questions, so they never leave this PC.
    """
    text = (url or "").strip() or DEFAULT_SERVER_URL
    wrong = LocalAIError(
        "The local AI server's address must be on this PC, like http://127.0.0.1:1234/v1."
    )
    try:
        parts = urlsplit(text)
        host = _LOCAL_HOSTS.get((parts.hostname or "").lower())
        port = parts.port or 80
    except ValueError:
        raise wrong from None
    if parts.scheme != "http" or host is None or "@" in parts.netloc or "\\" in text:
        raise wrong
    if parts.query or parts.fragment or any(ord(ch) <= 32 for ch in text):
        raise wrong
    return host, port, parts.path.rstrip("/") or "/v1"


def settings_problem(config: dict) -> str:
    """Why the chosen local AI can't be used as it is set up, or ""."""
    if config.get("namingModel") == SERVER:
        try:
            parse_address(config.get("namingServerUrl", ""))
        except LocalAIError as exc:
            return str(exc)
        return ""
    program, model = _llama_files(config)
    if program is None or program.name.lower() not in _PROGRAM_NAMES or not program.is_file():
        return "Set the path of llama.cpp's llama-server program in the settings."
    if model is None or model.suffix.lower() != ".gguf" or not model.is_file():
        return "Set the path of a .gguf model for llama.cpp in the settings."
    return ""


def _llama_files(config: dict) -> tuple[Optional[Path], Optional[Path]]:
    paths = (
        str(config.get(key) or "").strip().strip('"')
        for key in ("llamaServerPath", "llamaModelPath")
    )
    program, model = (Path(path) if path and Path(path).is_absolute() else None for path in paths)
    return program, model


def model_name(config: dict) -> str:
    """The model the settings name now; for a server without one, the first it offers.

    Saved answers are kept under this name, so another model is asked afresh.
    """
    if config.get("namingModel") == LLAMA:
        _program, model = _llama_files(config)
        return model.name if model else ""
    chosen = str(config.get("namingServerModel") or "").strip()
    if chosen:
        return chosen
    host, port, base = parse_address(config.get("namingServerUrl", ""))
    listed = _Server(host, port, base).get("/models", timeout=_MODELS_TIMEOUT)
    entries = listed.get("data") if isinstance(listed, dict) else None
    names = [str(entry.get("id") or "") for entry in entries or [] if isinstance(entry, dict)]
    name = next((name for name in names if name and "embed" not in name.lower()), "")
    if not name:
        raise LocalAIError("The local AI server offers no text model. Load one there first.")
    return name


# --- talking to a server -----------------------------------------------------------


class _Server:
    """One OpenAI-compatible server on this PC. No proxy, no redirects: plain http.client."""

    def __init__(
        self, host: str, port: int, base: str, key: str = "", label: str = "The local AI server"
    ) -> None:
        self.host, self.port, self.base, self.key, self.label = host, port, base, key, label

    def get(self, path: str, *, timeout: float, check: Callable[[], None] = lambda: None) -> dict:
        return self._call("GET", path, None, timeout, check)

    def post(self, path: str, body: dict, *, timeout: float, check: Callable[[], None]) -> dict:
        return self._call("POST", path, body, timeout, check)

    def _call(
        self,
        method: str,
        path: str,
        body: Optional[dict],
        timeout: float,
        check: Callable[[], None],
    ) -> dict:
        status, raw = self._exchange(method, path, body, timeout, check)
        try:
            answer = json.loads(raw)
        except ValueError:
            answer = None
        if status != 200:
            raise _Refused(status, f"{self.label} refused (HTTP {status}){_detail(answer)}")
        if not isinstance(answer, dict):
            raise LocalAIError(
                f"{self.label} sent an answer that isn't JSON. Is the address right?"
            )
        return answer

    def _exchange(
        self,
        method: str,
        path: str,
        body: Optional[dict],
        timeout: float,
        check: Callable[[], None],
    ) -> tuple[int, bytes]:
        """One request on its own thread, so that ``check`` can stop it by raising. (status, answer)."""
        connection = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        headers = {"Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        result: dict = {}

        def run() -> None:
            try:
                data = json.dumps(body).encode("utf-8") if body is not None else None
                connection.request(method, self.base + path, body=data, headers=headers)
                response = connection.getresponse()
                result["answer"] = response.status, response.read()
            except (OSError, http.client.HTTPException) as exc:
                result["error"] = exc

        worker = threading.Thread(target=run, name="warp-naming-ai", daemon=True)
        worker.start()
        try:
            while worker.is_alive():
                worker.join(_POLL)
                check()
        finally:
            # A stop closes the connection, which also makes the server give up on the answer.
            if worker.is_alive() and connection.sock is not None:
                try:
                    connection.sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            connection.close()
        if isinstance(result.get("error"), TimeoutError):
            raise LocalAIError(f"{self.label} did not answer within {timeout:g} s.")
        if "error" in result:
            raise LocalAIError(
                f"{self.label} can't be reached at {self.host}:{self.port}. Is it running?"
            )
        return result["answer"]


class _Refused(LocalAIError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def _detail(answer) -> str:
    error = answer.get("error") if isinstance(answer, dict) else None
    text = error.get("message") if isinstance(error, dict) else error
    return f": {str(text)[:300]}" if text else "."


def _ask(
    server: _Server, model: str, system_prompt: str, messages, max_lengths, check
) -> list[str]:
    """Every message's answer, without the model's thinking."""
    extra = dict(_NO_THINKING)
    texts = []
    for message, limit in zip(messages, max_lengths):
        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": message},
            ],
            "temperature": 0,
            "max_tokens": int(limit) + _THINKING_ROOM,
            "stream": False,
        }
        try:
            answer = server.post(
                "/chat/completions", {**body, **extra}, timeout=_ANSWER_TIMEOUT, check=check
            )
        except _Refused as exc:
            if not extra or exc.status not in (400, 422):
                raise
            # A server that doesn't know the switches for thinking: ask without them.
            extra = {}
            answer = server.post("/chat/completions", body, timeout=_ANSWER_TIMEOUT, check=check)
        texts.append(_answer_text(answer))
    return texts


def _answer_text(answer: dict) -> str:
    choices = answer.get("choices")
    first = (
        choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    )
    message = first.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    text = content if isinstance(content, str) else ""
    if "</think>" in text:
        return text.rsplit("</think>", 1)[1].strip()
    return "" if text.lstrip().startswith("<think>") else text.strip()


# --- llama.cpp ---------------------------------------------------------------------


class LlamaProcess:
    """A llama-server of our own, on a free port of this PC, behind a key only we know."""

    def __init__(self, program: Path, model: Path, log_path: Path) -> None:
        self.program, self.model, self.log_path = program, model, log_path
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        key = secrets.token_hex(16)
        self.server = _Server("127.0.0.1", port, "/v1", key, label="llama.cpp")
        self._health = _Server("127.0.0.1", port, "", key, label="llama.cpp")
        # LLAMA_* variables change llama-server's options; ours are the only ones it gets.
        env = {
            name: value
            for name, value in os.environ.items()
            if not name.upper().startswith("LLAMA_")
        }
        env["LLAMA_API_KEY"] = key
        env["PATH"] = str(program.parent) + os.pathsep + env.get("PATH", "")
        # Without a layer count llama.cpp fits the model to the graphics memory that is free.
        command = [
            str(program), "--model", str(model), "--host", "127.0.0.1", "--port", str(port),
            "--ctx-size", str(_CONTEXT), "--parallel", "1", "--jinja", "--no-webui",
        ]  # fmt: skip
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "wb") as log:
            try:
                self.process = subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    env=env,
                    cwd=str(program.parent),
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except OSError as exc:
                raise LocalAIError(f"llama.cpp could not be started: {exc}") from exc
        self._job = _end_with_this_process(self.process)

    def wait_until_loaded(self, check: Callable[[], None]) -> None:
        deadline = time.monotonic() + _LOAD_TIMEOUT
        while True:
            check()
            if self.process.poll() is not None:
                raise LocalAIError(
                    f"llama.cpp stopped while it loaded {self.model.name}{self._last_error()} "
                    f"The full log is {self.log_path}."
                )
            try:
                if self._health.get("/health", timeout=5, check=check).get("status") == "ok":
                    return
            except LocalAIError:
                pass  # not listening yet, or 503 while the model loads
            if time.monotonic() >= deadline:
                raise LocalAIError(
                    f"llama.cpp did not load {self.model.name} within {_LOAD_TIMEOUT} s."
                )
            time.sleep(_POLL)

    def _last_error(self) -> str:
        try:
            lines = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return "."
        errors = [
            line.strip() for line in lines if "error" in line.lower() or "failed" in line.lower()
        ]
        return f": {errors[-1][-300:].rstrip('.')}." if errors else "."

    def alive(self) -> bool:
        return self.process.poll() is None

    def stop(self) -> None:
        if self.alive():
            self.process.kill()  # it holds nothing that needs saving
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                pass
        job, self._job = self._job, None
        if job:
            _close_job(job)


def _end_with_this_process(process):
    """On Windows, have the system end llama-server when ComfyUI ends, however it does.

    Elsewhere a ComfyUI that is killed while it names leaves llama-server behind.
    """
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class Extended(ctypes.Structure):
        _fields_ = [
            ("Basic", Basic),
            ("IoInfo", ctypes.c_uint64 * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        return None
    limits = Extended()
    limits.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
    kernel.AssignProcessToJobObject(job, int(process._handle))
    return job


def _close_job(job) -> None:
    import ctypes
    from ctypes import wintypes

    close = ctypes.WinDLL("kernel32").CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close(job)


class LlamaKeeper:
    """Keeps llama-server loaded between naming jobs, and out of everyone else's way.

    A check names each new release in a job of its own, and loading takes seconds. So the
    model stays for a moment after a job, unless another workflow waits or comes in.
    """

    def __init__(self, start=LlamaProcess, linger: float = _LINGER) -> None:
        self._start, self._linger = start, linger
        self._lock = threading.Lock()
        self._kept = None
        self._timer: Optional[threading.Timer] = None
        self._wanted = False  # a workflow came in while a naming job ran

    def take(
        self, program: Path, model: Path, log_path: Path, check: Callable[[], None], make_room
    ):
        """The loaded llama-server for this model. The caller gives it back with ``give_back`` or stops it."""
        with self._lock:
            kept, self._kept = self._kept, None
            self._cancel_timer()
            self._wanted = False
        if kept is not None:
            if kept.alive() and (kept.program, kept.model) == (program, model):
                return kept
            kept.stop()
        make_room()
        process = self._start(program, model, log_path)
        try:
            process.wait_until_loaded(check)
        except BaseException:  # a stop in ComfyUI is no Exception
            process.stop()
            raise
        return process

    def give_back(self, process, others_wait: bool) -> None:
        with self._lock:
            if not others_wait and not self._wanted:
                self._kept = process
                self._timer = threading.Timer(self._linger, self.release)
                self._timer.daemon = True
                self._timer.start()
                return
        process.stop()

    def release(self) -> None:
        """Free the graphics card now; a naming job that runs frees it when it ends."""
        with self._lock:
            kept, self._kept = self._kept, None
            self._cancel_timer()
            self._wanted = True
        if kept is not None:
            kept.stop()

    def on_prompt(self, json_data):
        """ComfyUI's hook for every workflow that is queued: anything but naming needs the card."""
        if not (isinstance(json_data, dict) and json_data.get("client_id") == CLIENT_ID):
            self.release()
        return json_data

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None


KEEPER = LlamaKeeper()


# --- inside ComfyUI's queue --------------------------------------------------------


def answer(
    config: dict,
    model: str,
    system_prompt: str,
    messages,
    max_lengths,
    *,
    data_dir,
    check,
    make_room,
    others_wait,
) -> list[str]:
    """What the hidden node does: ask the AI the settings name, stopping when ``check`` raises."""
    # A shared workflow can hold this node. A message in parts may name a picture by its address,
    # which the AI server would fetch.
    if not isinstance(messages, list) or not all(isinstance(text, str) for text in messages):
        raise LocalAIError("The naming model is asked only text.")
    kind = config.get("namingModel")
    if kind not in KINDS:
        raise LocalAIError("No local AI is chosen for naming in Warp Studio's settings.")
    problem = settings_problem(config)
    if problem:
        raise LocalAIError(problem)
    if kind == SERVER:
        chosen = str(config.get("namingServerModel") or "").strip()
        if chosen and chosen != model:
            raise LocalAIError(
                "The naming model was changed while this job waited. Start it again."
            )
        server = _Server(*parse_address(config.get("namingServerUrl", "")))
        return _ask(server, model, system_prompt, messages, max_lengths, check)
    program, gguf = _llama_files(config)
    if gguf.name != model:
        raise LocalAIError("The naming model was changed while this job waited. Start it again.")
    process = KEEPER.take(program, gguf, Path(data_dir) / "llama-server.log", check, make_room)
    try:
        texts = _ask(process.server, model, system_prompt, messages, max_lengths, check)
    except BaseException:
        process.stop()
        raise
    KEEPER.give_back(process, others_wait())
    return texts


_config_store = None


def connect(config_store) -> None:
    """Give the hidden node the updater's settings, and make room when a workflow is queued."""
    global _config_store
    _config_store = config_store
    atexit.register(KEEPER.release)
    try:
        from server import PromptServer  # type: ignore

        PromptServer.instance.add_on_prompt_handler(KEEPER.on_prompt)
    except (ImportError, AttributeError):
        pass  # outside ComfyUI, or an older one: the linger time still ends it


def run_node(model: str, system_prompt: str, messages: str, max_lengths: str) -> list[str]:
    """The hidden node's work, on ComfyUI's own worker thread."""
    import comfy.model_management as management  # type: ignore

    if _config_store is None:
        raise LocalAIError("Warp Studio's settings aren't loaded.")

    def make_room() -> None:
        management.unload_all_models()
        management.soft_empty_cache()

    return answer(
        _config_store.get(),
        model,
        system_prompt,
        json.loads(messages),
        json.loads(max_lengths),
        data_dir=_config_store.data_dir,
        check=management.throw_exception_if_processing_interrupted,
        make_room=make_room,
        others_wait=_others_wait,
    )


def _others_wait() -> bool:
    """Whether a workflow that isn't a naming job waits in ComfyUI's queue. Unsure counts as yes."""
    try:
        from server import PromptServer  # type: ignore

        _running, waiting = PromptServer.instance.prompt_queue.get_current_queue_volatile()
        return any(item[3].get("client_id") != CLIENT_ID for item in waiting)
    except Exception:  # noqa: BLE001 - another ComfyUI's queue may look different
        return True


class LocalAIGenerator(ComfyTextGenerator):
    """``ComfyTextGenerator`` with the hidden node in place of Generate Text.

    ``problem``: why it can't answer. Raised by the first question, as a failure of
    Generate Text is, so every caller already shows it.
    """

    def __init__(
        self, base_url: str, model: str, system_prompt: str, *, problem: str = "", **options
    ) -> None:
        super().__init__(base_url, model, system_prompt, **options)
        self.problem = problem
        self._answered = False

    def generate(self, messages: list[str], max_lengths: Optional[list[int]] = None) -> list[str]:
        if self.problem:
            raise NamingModelError(self.problem)
        texts = super().generate(messages, max_lengths)
        if messages and not self._answered and not any(texts):
            raise NamingModelError(
                f"{self.clip_name} answered nothing. If it is a thinking model, turn its thinking off."
            )
        self._answered = self._answered or any(texts)
        return texts

    def _graph(self, messages: list[str], max_lengths: Optional[list[int]]) -> dict:
        limits = [
            max_lengths[i] if max_lengths and i < len(max_lengths) else 160
            for i in range(len(messages))
        ]
        return {"1": {"class_type": LOCAL_AI_NODE, "inputs": {
            "model": self.clip_name,
            "system_prompt": self.system_prompt,
            # As text: ComfyUI takes a list of two for a link to another node.
            "messages": json.dumps(messages),
            "max_lengths": json.dumps(limits),
        }}}  # fmt: skip

    def _texts(self, outputs: dict, count: int) -> list[str]:
        texts = (outputs.get("1") or {}).get("text") or []
        return [str(texts[i]) if i < len(texts) else "" for i in range(count)]


def find_model(config: dict) -> tuple[str, str]:
    """The chosen local AI's model and "", or "" and why there is none. May ask the server."""
    try:
        return model_name(config), ""
    except LocalAIError as exc:
        return "", str(exc)
