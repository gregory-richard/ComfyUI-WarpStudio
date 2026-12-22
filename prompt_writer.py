"""Prompt Writer backend: a small OpenAI-compatible LLM client.

Stdlib only, so it can be tested without ComfyUI or aiohttp. The aiohttp
routes are attached by ``register``, which ``warp_pipe._register_routes`` calls.

Secrets: an API key is only ever attached to a request whose host is the host
the key belongs to. A workflow that points ``base_url`` somewhere else can
therefore never receive the user's key. Keys are never logged, returned or
written, and are scrubbed from any error text.
"""

import asyncio
import base64
import datetime
import http.client
import ipaddress
import json
import logging
import math
import mimetypes
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://nano-gpt.com/api/v1"
SETTING_DIR = "WarpStudio.PromptWriter.SystemPromptDir"
KEY_FILE_NAME = "warp-studio/llm_keys.json"
# What was asked and what came back, one JSON line each, kept on this machine.
LOG_FILE_NAME = "warp-studio/llm_log.jsonl"
# The system prompt folder chosen on this PC: the only one that is read.
FOLDER_FILE_NAME = "warp-studio/llm_prompt_folder.json"
ELSEWHERE_ERROR = "Only on the PC running ComfyUI."
FOLDER_NOT_CHOSEN_ERROR = (
    "Choose the system prompt folder in Settings on the PC running ComfyUI. "
    "If it is already there, empty the field and enter it again."
)
# Set in a request's settings when its folder may not be read (see prompt_settings).
_FOLDER_REFUSED = "_warpStudioFolderRefused"
LOG_MAX_BYTES = 20 * 1024 * 1024
NANOGPT_ENV = "NANOGPT_API_KEY"
NANOGPT_HOSTS = frozenset({"nano-gpt.com", "api.nano-gpt.com"})
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
CHAT_TIMEOUT = 180
TITLE_TIMEOUT = 30
MODELS_TIMEOUT = 30
MODELS_TTL = 3600
DEFAULT_TEMPERATURE = 0.6
# How much a model may think first, as NanoGPT names it. Not sent at all means the model's default.
REASONING_LEVELS = frozenset({"none", "minimal", "low", "medium", "high", "xhigh", "max"})
MAX_REFERENCES = 8
IMPROVE_REQUEST = "Improve this prompt. Keep what it describes."
# Many chat templates refuse a conversation whose first turn is the model's.
BASE_REQUEST = "Write the current version of the prompt."
# A thought cut off by a token limit never closes, and is still only a thought.
_THINK = re.compile(r"(?s)<think>.*?(?:</think>|\Z)")
_THINK_OPEN = "<think>"
_THINK_CLOSE = "</think>"
# A system prompt may tell the model to ask instead of writing. This is how it says so.
QUESTION_MARKER = "===QUESTION==="
QUESTION_RULE = (
    "If you ask the user a question instead of writing the prompt, begin your reply with a "
    f"line containing exactly {QUESTION_MARKER} and write only the question after it."
)
MAX_TURNS = 8
MAX_TURN_CHARS = 4000


def _read_version() -> str:
    try:
        return (Path(__file__).resolve().parent / "version.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return "unknown"


USER_AGENT = "ComfyUI-WarpPipe/" + _read_version()

# {base_url: (monotonic time, models)}
_MODEL_CACHE: dict = {}


class PromptWriterError(Exception):
    """An error whose message is shown to the user as-is."""


def _host(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def _key_name(url: str) -> str:
    """What a key for ``url`` is saved under: its host, for this PC's own address with the port.

    Each port of this PC is another program, and a key saved for one lets other devices
    reach it (``check_provider``).
    """
    host = _host(url)
    if host not in LOCAL_HOSTS:
        return host
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return ""
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def _saved_key(name: str, key_file: Path | None) -> str | None:
    """The key the key file holds under ``name``."""
    if not name or key_file is None:
        return None
    try:
        data = json.loads(Path(key_file).read_bytes())  # bytes: an editor may add a BOM
    except (OSError, ValueError):
        return None
    for saved, key in data.items() if isinstance(data, dict) else ():
        if (
            isinstance(saved, str)
            and saved.strip().lower() == name
            and isinstance(key, str)
            and key
        ):
            return key
    return None


def key_for(url: str, env: Mapping[str, str], key_file: Path | None) -> str | None:
    """The API key for the host of ``url``, or None. Keys are bound to hosts (``_key_name``).

    A key saved for this PC's own address without a port, as up to 1.3.0, fits every port.
    """
    host = _host(url)
    key = _saved_key(_key_name(url), key_file) or _saved_key(host, key_file)
    if not key and host in NANOGPT_HOSTS:
        key = env.get(NANOGPT_ENV)
    return key or None


def check_url(url: str) -> None:
    """Refuse anything but https, or plain http to the local machine."""
    if "\\" in (url or ""):
        raise PromptWriterError("base_url must not contain a backslash")
    try:
        parts = urllib.parse.urlsplit(url or "")
        host = (parts.hostname or "").lower()
        has_user = parts.username is not None or parts.password is not None
        _ = parts.port  # raises when it is no port
    except ValueError:
        raise PromptWriterError(f"Invalid base_url: {url!r}") from None
    if parts.scheme not in ("http", "https"):
        raise PromptWriterError("base_url must start with https://")
    if not host:
        raise PromptWriterError("base_url has no host")
    if has_user:
        # Parsers disagree on which host "a@b" names; the key must never guess.
        raise PromptWriterError("base_url must not contain a user name or password")
    if parts.scheme == "http" and host not in LOCAL_HOSTS:
        raise PromptWriterError(
            f"Plain http:// is only allowed for localhost; use https:// for {host}"
        )


def _is_loopback(host: str) -> bool:
    """This computer: localhost or a loopback address."""
    host = (host or "").lower().rstrip(".")
    if host in LOCAL_HOSTS or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _is_local(host: str) -> bool:
    """This computer or the local network: localhost, or a loopback, private or link-local address."""
    host = (host or "").lower().rstrip(".")
    if host in LOCAL_HOSTS or host.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return (
        address.is_loopback
        or address.is_private
        or address.is_link_local
        or address.is_unspecified
        or address.is_reserved
    )


def check_provider(base_url: str, key_file: Path | None, *, this_pc: bool = False) -> None:
    """Refuse a provider the user never chose: only NanoGPT, this computer, or a saved key's host.

    The address comes from ComfyUI's settings, which other code can change; a key can
    only be saved through the Prompt Writer's own guarded route, on this PC. So a
    prompt, its chat and its pictures never go to a host the user did not save a key
    for. This PC's own address needs no key only when asked for on this PC
    (``this_pc``): from another device it would reach services that only this PC may.
    There, a saved key opens the one port it was saved for.
    """
    check_url(base_url)
    if "?" in base_url or "#" in base_url:
        raise PromptWriterError("base_url must not contain ? or #")
    host = _host(base_url)
    if host in NANOGPT_HOSTS or (host in LOCAL_HOSTS and this_pc):
        return
    if _saved_key(_key_name(base_url), key_file) is not None:
        return
    if host in LOCAL_HOSTS:
        raise PromptWriterError(
            f"{host} is the PC running ComfyUI. From another device, save a key for it under ⚙ "
            "in the Prompt Writer on the PC running ComfyUI first (any text, for a provider "
            "that needs none)."
        )
    raise PromptWriterError(
        f"{host} has no saved key. If it is the provider you set, save its key under ⚙ "
        "in the Prompt Writer (any text, for a provider that needs none). Prompts go only "
        "to NanoGPT, to this computer, or to a provider with a saved key."
    )


class _KeySafeRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect has to meet the rules a base URL meets, and the key stays with its host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        if _is_local(_host(newurl)) and not _is_local(_host(req.full_url)):
            raise PromptWriterError("The provider redirected to this computer or network; refused")
        follow = super().redirect_request(req, fp, code, msg, headers, newurl)
        if follow is not None and _key_name(newurl) not in _key_names(req.full_url):
            follow.remove_header("Authorization")
        return follow


class _ProxyForOthers(urllib.request.ProxyHandler):
    """The system's proxy, but not for a server on this PC: its key and prompts stay here."""

    def proxy_open(self, req, proxy, type):
        if _is_loopback(_host(req.full_url)):
            return None  # not handled here: the plain HTTP(S) handler connects directly
        return super().proxy_open(req, proxy, type)


def _web_opener() -> urllib.request.OpenerDirector:
    """urllib's usual opener without its file:, ftp: and data: handlers: only HTTP(S) is ever opened."""
    opener = urllib.request.OpenerDirector()
    for handler in (
        _ProxyForOthers(),
        urllib.request.UnknownHandler(),
        urllib.request.HTTPHandler(),
        urllib.request.HTTPSHandler(),
        urllib.request.HTTPDefaultErrorHandler(),
        _KeySafeRedirect(),
        urllib.request.HTTPErrorProcessor(),
    ):
        opener.add_handler(handler)
    return opener


_open = _web_opener().open


def _scrub(text: str, api_key: str | None) -> str:
    if api_key:
        text = text.replace(api_key, "***")
    return text


def _error_message(code: int, raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace").strip()
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict) and isinstance(err.get("message"), str) and err["message"].strip():
            return err["message"].strip()
        if isinstance(err, str) and err.strip():
            return err.strip()
        if isinstance(data.get("message"), str) and data["message"].strip():
            return data["message"].strip()
    return f"HTTP {code}: {text[:300] or 'no response body'}"


def _broke_off(
    host: str, exc: Exception, api_key: str | None, timeout: float
) -> "PromptWriterError":
    """A connection that failed while the answer was being read."""
    if isinstance(exc, TimeoutError):
        return PromptWriterError(f"{host} did not answer within {timeout} s")
    return PromptWriterError(
        _scrub(f"The connection to {host} broke off ({type(exc).__name__})", api_key)
    )


def _json_body(raw: bytes, host: str):
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError:
        raise PromptWriterError(f"{host} returned a response that is not JSON") from None


def _request(url, *, api_key, body=None, timeout, opener):
    resp = _send(url, api_key=api_key, body=body, timeout=timeout, opener=opener)
    host = _host(url)
    try:
        with resp:
            raw = resp.read()
    except (OSError, http.client.HTTPException) as exc:
        raise _broke_off(host, exc, api_key, timeout) from None
    return _json_body(raw, host)


def _send(url, *, api_key, body=None, timeout, opener):
    """The open response to a request; whoever reads it closes it."""
    check_url(url)
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    host = _host(url)
    try:
        return opener(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read() or b""
        except Exception:
            raw = b""
        raise PromptWriterError(_scrub(_error_message(exc.code, raw), api_key)) from None
    except http.client.HTTPException as exc:
        raise _broke_off(host, exc, api_key, timeout) from None
    except OSError as exc:
        reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        if isinstance(reason, TimeoutError):
            raise _broke_off(host, reason, api_key, timeout) from None
        raise PromptWriterError(_scrub(f"Could not reach {host}: {reason}", api_key)) from None


def _price(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def map_models(payload: dict) -> list:
    """Normalise a /models payload (NanoGPT detailed or plain OpenAI)."""
    items = payload.get("data") if isinstance(payload, dict) else None
    out = []
    for item in items or ():
        if not isinstance(item, dict) or not item.get("id"):
            continue
        pricing = item.get("pricing") if isinstance(item.get("pricing"), dict) else {}
        caps = item.get("capabilities") if isinstance(item.get("capabilities"), dict) else {}
        prompt = pricing.get("prompt", pricing.get("input"))
        completion = pricing.get("completion", pricing.get("output"))
        model_id = str(item["id"])
        out.append(
            {
                "id": model_id,
                "name": str(item.get("name") or model_id),
                "prompt_price": _price(prompt),
                "completion_price": _price(completion),
                "vision": bool(caps.get("vision")),
            }
        )
    out.sort(key=lambda m: m["name"].lower())
    return out


def _endpoint(base_url: str, path: str) -> str:
    return (base_url or "").rstrip("/") + path


def list_models(
    base_url: str,
    *,
    api_key: str | None,
    refresh: bool = False,
    opener=_open,
) -> list:
    check_url(base_url)
    cached = _MODEL_CACHE.get(base_url)
    if cached and not refresh and time.monotonic() - cached[0] < MODELS_TTL:
        return cached[1]
    payload = _request(
        _endpoint(base_url, "/models?detailed=true"),
        api_key=api_key,
        timeout=MODELS_TIMEOUT,
        opener=opener,
    )
    models = map_models(payload)
    _MODEL_CACHE[base_url] = (time.monotonic(), models)
    return models


def _folder(folder: str | None) -> Path:
    if not folder or not str(folder).strip():
        raise PromptWriterError(
            "Choose the system prompt folder in Settings → Warp Studio → Prompt Writer."
        )
    text = str(folder).strip()
    # Checked before the disk: on Windows, merely looking at \\host\share logs in there,
    # and either slash, in any mix (//host, /\host), names one.
    if text.replace("/", "\\").startswith("\\\\"):
        raise PromptWriterError("The system prompt folder must be on this PC, not a network share.")
    path = Path(text)
    if not path.is_absolute():
        raise PromptWriterError("Use a full folder path for the system prompt folder.")
    if not path.is_dir():
        raise PromptWriterError(f"System prompt folder not found: {path}")
    return path


def _prompt_version(name: str) -> tuple:
    """The numbers of the last vN.N.N in a file name, empty when it has none."""
    found = re.findall(r"v(\d+(?:\.\d+)*)", name, flags=re.IGNORECASE)
    return tuple(int(part) for part in found[-1].split(".")) if found else ()


def prompt_settings(settings, *, this_pc: bool, folder_file: Path | None) -> dict:
    """``settings`` with the system prompt folder, if it may be read.

    The folder comes from ComfyUI's settings, which any client can change. So only the
    folder chosen on this PC (``save_prompt_folder``, kept in ``folder_file``) is read,
    on this PC too: the prompt's name is a setting as well, and the text of the prompt
    used is kept in the chats, which every device can read. For any other folder the
    settings say why not (``_settings_folder``).
    """
    settings = dict(settings or {})
    settings.pop(_FOLDER_REFUSED, None)  # only ever set here, never read from the file
    folder = str(settings.get(SETTING_DIR) or "").strip()
    if not folder or folder_file is None:
        return settings
    if _same_folder(folder, _remembered_folder(folder_file)):
        return settings
    settings[SETTING_DIR] = None
    settings[_FOLDER_REFUSED] = FOLDER_NOT_CHOSEN_ERROR
    if this_pc:  # a folder that can't be chosen says what is wrong with it
        try:
            _folder(folder)
        except PromptWriterError as exc:
            settings[_FOLDER_REFUSED] = str(exc)
    return settings


def save_prompt_folder(folder_file: Path, folder: str) -> dict:
    """Make ``folder`` the system prompt folder that is read; for this PC's own choice.

    It must be a folder on this PC (``_folder``); an empty one forgets the choice.
    """
    folder = str(folder or "").strip()
    if not folder:
        Path(folder_file).unlink(missing_ok=True)
        return {"folder": ""}
    _folder(folder)
    _replace_file(Path(folder_file), json.dumps({"folder": folder}))
    return {"folder": folder}


def _settings_folder(settings) -> str | None:
    """The system prompt folder of ``prompt_settings``' result; raises when it may not be read."""
    settings = settings or {}
    refused = settings.get(_FOLDER_REFUSED)
    if refused:
        raise PromptWriterError(refused)
    return settings.get(SETTING_DIR)


def _same_folder(one: str | None, other: str | None) -> bool:
    if not one or not other:
        return False
    return os.path.normcase(os.path.normpath(one)) == os.path.normcase(os.path.normpath(other))


def _remembered_folder(folder_file: Path) -> str | None:
    try:
        data = json.loads(Path(folder_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    folder = data.get("folder") if isinstance(data, dict) else None
    return folder if isinstance(folder, str) and folder.strip() else None


def system_prompt_names(folder: str | None) -> list:
    """The .txt files in the folder: newest version first, unversioned names last."""
    path = _folder(folder)
    names = sorted(
        (p.name for p in path.iterdir() if p.is_file() and p.suffix.lower() == ".txt"),
        key=str.lower,
    )
    versioned = [name for name in names if _prompt_version(name)]
    versioned.sort(key=_prompt_version, reverse=True)
    return versioned + [name for name in names if not _prompt_version(name)]


def read_system_prompt(folder: str | None, name: str) -> str:
    path = _folder(folder)
    name = name or ""
    if not name or "/" in name or "\\" in name or ".." in name or not name.lower().endswith(".txt"):
        raise PromptWriterError(f"Not a system prompt file name: {name!r}")
    target = path / name
    if not target.is_file() or target.resolve().parent != path.resolve():
        raise PromptWriterError(f"System prompt not found: {name}")
    try:
        return target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise PromptWriterError(f"Could not read system prompt {name}: {exc}") from None


def build_messages(
    system: str,
    idea: str,
    previous_result: str | None,
    image_data_urls: list,
    turns=(),
) -> list:
    """The base as the model's own answer, the request, then each question and its answer."""
    messages = [{"role": "system", "content": system}]
    if previous_result:
        messages.append({"role": "user", "content": BASE_REQUEST})
        messages.append({"role": "assistant", "content": previous_result})
    text = IMPROVE_REQUEST if previous_result and not idea else idea
    if image_data_urls:
        content = [{"type": "text", "text": text}]
        content += [{"type": "image_url", "image_url": {"url": url}} for url in image_data_urls]
    else:
        content = text
    messages.append({"role": "user", "content": content})
    for turn in turns:
        messages.append({"role": "assistant", "content": f"{QUESTION_MARKER}\n{turn['question']}"})
        messages.append({"role": "user", "content": turn["answer"]})
    return messages


def parse_reply(payload: dict) -> str:
    """The visible answer; reasoning fields and <think> blocks are dropped."""
    try:
        content = payload["choices"][0]["message"].get("content")
    except (KeyError, IndexError, TypeError, AttributeError):
        content = None
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    text = _split_think(content)[1] if isinstance(content, str) else ""
    if not text:
        raise PromptWriterError("The model returned no text")
    return text


def parse_reasoning(payload: dict) -> str:
    """What the model thought before answering: a reasoning field, or its <think> blocks."""
    try:
        message = payload["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        return ""
    if not isinstance(message, dict):
        return ""
    for key in ("reasoning", "reasoning_content"):
        if isinstance(message.get(key), str) and message[key].strip():
            return message[key].strip()
    content = message.get("content")
    if not isinstance(content, str):
        return ""
    return _split_think(content)[0]


def _orphan_close(text: str) -> int:
    """Where a </think> with no <think> before it starts, or -1.

    A reasoning model whose chat template already wrote the opening tag sends
    its thought and then only the closing one.
    """
    close = text.find(_THINK_CLOSE)
    opened = text.find(_THINK_OPEN)
    return close if close >= 0 and (opened < 0 or close < opened) else -1


def _split_think(content: str) -> tuple:
    """(thought, answer) of a whole reply, both stripped."""
    thoughts = []
    orphan = _orphan_close(content)
    if orphan >= 0:
        thoughts.append(content[:orphan])
        content = content[orphan + len(_THINK_CLOSE) :]
    thoughts += re.findall(r"(?s)<think>(.*?)(?:</think>|\Z)", content)
    thought = "\n".join(m.strip() for m in thoughts).strip()
    return thought, _THINK.sub("", content).strip()


def _held_back(text: str, tags) -> int:
    """How much of the end of `text` may be the start of one of `tags`, finished by the next piece."""
    return max(
        (
            k
            for tag in tags
            for k in range(min(len(tag) - 1, len(text)), 0, -1)
            if text.endswith(tag[:k])
        ),
        default=0,
    )


class _ThinkSplitter:
    """Splits streamed content into thought and answer at <think> tags, wherever a piece cuts one.

    `feed` returns (thought, answer, retract). `retract` is true once, when a
    </think> comes before any <think>: the answer handed out before this piece
    was thought as well, and the caller must take it back.
    """

    def __init__(self):
        self.inside = False
        self.held = ""
        # Only before the first tag can a </think> be one whose <think> was never sent.
        self.tagged = False

    def feed(self, piece: str) -> tuple:
        text = self.held + piece
        self.held = ""
        thought, answer, retract = [], [], False
        while text:
            if self.inside:
                tags = (_THINK_CLOSE,)
            elif self.tagged:
                tags = (_THINK_OPEN,)
            else:
                tags = (_THINK_OPEN, _THINK_CLOSE)
            into = thought if self.inside else answer
            found = [(text.find(tag), tag) for tag in tags if tag in text]
            if not found:
                keep = _held_back(text, tags)
                into.append(text[: len(text) - keep])
                self.held = text[len(text) - keep :]
                break
            at, tag = min(found)
            self.tagged = True
            if tag == _THINK_CLOSE and not self.inside:
                thought += answer
                thought.append(text[:at])
                answer = []
                retract = True
            else:
                into.append(text[:at])
                self.inside = not self.inside
            text = text[at + len(tag) :]
        return "".join(thought), "".join(answer), retract

    def flush(self) -> tuple:
        held, self.held = self.held, ""
        return (held, "") if self.inside else ("", held)


def _estimate_tokens(chars: int) -> int:
    return max(1, round(chars / 4))


def _stream_chunks(resp, stopped=None):
    """The JSON object of each server-sent event, up to [DONE]. A stop is heard on
    every line, keep-alive comments included: a model may think a long time in silence."""
    for raw in resp:
        if stopped is not None and stopped():
            raise PromptWriterError("Stopped")
        line = raw.decode("utf-8", "replace").strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            return
        try:
            chunk = json.loads(data)
        except ValueError:
            continue
        if isinstance(chunk, dict):
            yield chunk


def _read_stream(resp, on_delta, stopped) -> dict:
    """A streamed reply, passed on piece by piece, put back together as a whole one."""
    split = _ThinkSplitter()
    thought, answer, usage, chars = [], [], {}, 0
    for chunk in _stream_chunks(resp, stopped):
        # A provider that fails after it began to stream says so in an event of its own.
        if chunk.get("error"):
            raise PromptWriterError(_error_message(200, json.dumps(chunk).encode("utf-8")))
        if isinstance(chunk.get("usage"), dict):
            usage = chunk["usage"]
        choices = chunk.get("choices") if isinstance(chunk.get("choices"), list) else []
        delta = choices[0].get("delta") if choices and isinstance(choices[0], dict) else None
        if not isinstance(delta, dict):
            continue
        think = next(
            (
                delta[key]
                for key in ("reasoning_content", "reasoning")
                if isinstance(delta.get(key), str)
            ),
            "",
        )
        content = delta.get("content") if isinstance(delta.get("content"), str) else ""
        more, text, retract = split.feed(content)
        if retract:
            thought += answer
            answer = []
        think += more
        if not think and not text and not retract:
            continue
        thought.append(think)
        answer.append(text)
        chars += len(think) + len(text)
        if on_delta is not None:
            running = usage.get("completion_tokens")
            tokens = running if isinstance(running, int) else _estimate_tokens(chars)
            # The fourth argument only when it is true, so a listener of three still hears every other piece.
            if retract:
                on_delta(think, text, tokens, True)
            else:
                on_delta(think, text, tokens)
    think, text = split.flush()
    thought.append(think)
    answer.append(text)
    message = {"content": "".join(answer), "reasoning": "".join(thought)}
    return {"choices": [{"message": message}], "usage": usage}


def cost_of(payload: dict, model: dict | None) -> float | None:
    """USD: the provider's own figure if it sends one, else usage x listed prices."""
    usage = payload.get("usage") if isinstance(payload, dict) else None
    if not isinstance(usage, dict):
        return None
    reported = _price(usage.get("cost"))
    if reported is not None:
        return reported
    if not model:
        return None
    pp, cp = model.get("prompt_price"), model.get("completion_price")
    if pp is None or cp is None:
        return None
    try:
        return (
            float(usage.get("prompt_tokens") or 0) * pp
            + float(usage.get("completion_tokens") or 0) * cp
        ) / 1_000_000
    except (TypeError, ValueError):
        return None


def write(
    base_url: str,
    model_id: str,
    system: str,
    temperature: float,
    idea: str,
    previous_result: str | None,
    image_data_urls: list,
    *,
    api_key: str | None,
    model: dict | None,
    opener=_open,
    turns=(),
    on_delta=None,
    stopped=None,
    reasoning_effort: str | None = None,
) -> dict:
    """Streamed when the server streams: `on_delta(thinking, text, tokens)` hears each piece,
    and `stopped()` returning true ends the request."""
    body = {
        "model": model_id,
        "temperature": temperature,
        "stream": True,
        "stream_options": {"include_usage": True},
        "messages": build_messages(system, idea, previous_result, image_data_urls, turns),
    }
    if reasoning_effort:
        body["reasoning_effort"] = reasoning_effort
    url = _endpoint(base_url, "/chat/completions")
    host = _host(url)
    start = time.monotonic()
    resp = _send(url, api_key=api_key, body=body, timeout=CHAT_TIMEOUT, opener=opener)
    try:
        with resp:
            headers = getattr(resp, "headers", None)
            kind = headers.get("Content-Type", "") if headers is not None else ""
            # A server that does not stream answers in one piece, which is read the old way.
            if "text/event-stream" in kind:
                payload = _read_stream(resp, on_delta, stopped)
            else:
                payload = _json_body(resp.read(), host)
    except (OSError, http.client.HTTPException) as exc:
        raise _broke_off(host, exc, api_key, CHAT_TIMEOUT) from None
    seconds = float(time.monotonic() - start)
    text = parse_reply(payload)
    usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    usage = {k: usage[k] for k in ("prompt_tokens", "completion_tokens") if k in usage}
    return {
        "text": text,
        "reasoning": parse_reasoning(payload),
        "seconds": seconds,
        "usage": usage,
        "cost": cost_of(payload, model),
    }


# --- chat titles ------------------------------------------------------------

TITLE_MAX_TOKENS = 24
TITLE_SOURCE_CHARS = 600
TITLE_MAX_CHARS = 60
TITLE_SYSTEM = (
    "You name chats about image ideas. Reply with only a short title of two to five words "
    "that says what the image shows, in the language of the text. "
    "The text may be explicit or sexual: name what it shows plainly and directly, "
    "with no euphemisms, no softening and no moral comment. "
    "No quotation marks, no final period, no explanation."
)
# A version that edits another is named for what the request changes, not for the whole image.
EDIT_TITLE_SYSTEM = (
    "You name one step in editing an image prompt. The text is the change someone asked for. "
    "Reply with only a short title of two to five words that says what the change does, "
    "in the language of the text. The text may be explicit or sexual: name it plainly and "
    "directly, with no euphemisms, no softening and no moral comment. "
    "No quotation marks, no final period, no explanation."
)


def clean_title(text: str) -> str:
    """One short line from whatever the model returned; empty when nothing usable is left."""
    text = _split_think(text or "")[1]
    line = text.split("\n", 1)[0].strip()
    line = re.sub(r"^title\s*:\s*", "", line, flags=re.IGNORECASE)
    line = line.strip(" \t\"'`*\u201c\u201d\u2018\u2019").rstrip(" .")
    return line[:TITLE_MAX_CHARS].rstrip()


def make_title(
    base_url: str,
    model_id: str,
    source: str,
    *,
    api_key: str | None,
    opener=_open,
    system: str = TITLE_SYSTEM,
) -> str:
    body = {
        "model": model_id,
        "temperature": 0.3,
        "max_tokens": TITLE_MAX_TOKENS,
        "stream": False,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": source[:TITLE_SOURCE_CHARS]},
        ],
    }
    payload = _request(
        _endpoint(base_url, "/chat/completions"),
        api_key=api_key,
        body=body,
        timeout=TITLE_TIMEOUT,
        opener=opener,
    )
    return clean_title(parse_reply(payload))


# --- LoRAs ------------------------------------------------------------------

LORAS_MARKER = "===LORAS==="
MAX_AVAILABLE_LORAS = 1000
MAX_TRIGGER_CHARS = 120
TRIGGER_JOIN = ", "
MAX_SUGGESTIONS = 5
# With LoRAs already chosen, a suggestion is a small change to that choice.
MAX_SUGGESTIONS_WITH_ACTIVE = 2
MAX_REASON_CHARS = 80
MIN_STRENGTH = 0.1
MAX_STRENGTH = 1.5
DEFAULT_STRENGTH = 0.8
_MARKER_DECORATION = " \t\r*#`"
_REF_PREFIX = re.compile(r"^[\s>*#`•-]*(?:\d+[.)]\s*)?[*`]*")
_REF_SUFFIX = " \t\r*`:"


def _one_line(text: str) -> str:
    """Titles and triggers come from downloaded sidecars and must stay on their line."""
    return " ".join(text.split())


def _clean_triggers(raw) -> list:
    """The strings, cut so that joined they fit in MAX_TRIGGER_CHARS."""
    kept = []
    used = 0
    for word in raw if isinstance(raw, list) else ():
        word = _one_line(word) if isinstance(word, str) else ""
        if not word:
            continue
        room = MAX_TRIGGER_CHARS - used - (len(TRIGGER_JOIN) if kept else 0)
        if room <= 0:
            break
        word = word[:room].rstrip()
        kept.append(word)
        used += len(word) + (len(TRIGGER_JOIN) if len(kept) > 1 else 0)
    return kept


def _clean_lora(raw) -> dict | None:
    title = (
        _one_line(raw["title"])
        if isinstance(raw, dict) and isinstance(raw.get("title"), str)
        else ""
    )
    return {"title": title, "triggers": _clean_triggers(raw.get("triggers"))} if title else None


def _list_of(raw) -> list:
    return raw if isinstance(raw, list) else []


def clean_loras(raw) -> dict | None:
    """The `loras` of a request, fit to go in a prompt. None means it was not sent."""
    if not isinstance(raw, dict):
        return None
    available = []
    for item in _list_of(raw.get("available")):
        lora = _clean_lora(item)
        ref = _one_line(item["ref"]) if lora and isinstance(item.get("ref"), str) else ""
        if ref:
            available.append({"ref": ref, **lora})
        if len(available) == MAX_AVAILABLE_LORAS:
            break
    active = [lora for lora in map(_clean_lora, _list_of(raw.get("active"))) if lora]
    return {"available": available, "active": active}


def _lora_line(lora: dict) -> str:
    parts = [lora["ref"]] if "ref" in lora else []
    parts.append(lora["title"])
    if lora.get("triggers"):
        parts.append("triggers: " + TRIGGER_JOIN.join(lora["triggers"]))
    return " | ".join(parts)


def _suggestion_limit(loras: dict) -> int:
    return MAX_SUGGESTIONS_WITH_ACTIVE if loras.get("active") else MAX_SUGGESTIONS


def lora_instructions(loras: dict) -> str:
    """The rules and lists that follow the master prompt; empty when there are no LoRAs."""
    available = loras.get("available") or []
    active = loras.get("active") or []
    if not available and not active:
        return ""
    blocks = [
        "LoRAs: a LoRA is an add-on for the image model that teaches it a subject or a style.",
        # The list comes first: after 200 lines the model forgets an instruction placed before it.
        "AVAILABLE LoRAs:\n" + ("\n".join(map(_lora_line, available)) if available else "(none)"),
    ]
    if active:
        blocks.append(
            "ACTIVE LoRAs are already loaded for this image, and the user chose them. Write the "
            "prompt to work with them, and use their trigger words where they fit:\n"
            + "\n".join(map(_lora_line, active))
        )
    blocks.append(
        "Never use trigger words of LoRAs that are not active, "
        "and never mention LoRAs in the prompt."
    )
    blocks.append(QUESTION_RULE)
    keep_close = (
        "Keep close to the ACTIVE LoRAs: suggest a LoRA only for something they do not already "
        "cover, and never one that does the same job as an active LoRA or works against it. "
        "Often none is needed. "
        if active
        else ""
    )
    blocks.append(
        f"After the complete prompt, even if you were told to write only the prompt, write a "
        f"line containing exactly {LORAS_MARKER} and then at most {_suggestion_limit(loras)} "
        "lines of the form REF | strength | reason for AVAILABLE LoRAs that would clearly help "
        f"this image. {keep_close}"
        "The strength is between 0.4 and 1.2 and the reason is at most 6 words. "
        "If none would help, write only the marker line."
    )
    return "\n\n".join(blocks)


def _is_marker(line: str) -> bool:
    return line.strip(_MARKER_DECORATION).upper() == LORAS_MARKER


def _bare_ref(text: str) -> str:
    return _REF_PREFIX.sub("", text).rstrip(_REF_SUFFIX)


def _strength(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        return DEFAULT_STRENGTH
    if not math.isfinite(value):
        return DEFAULT_STRENGTH
    return round(min(MAX_STRENGTH, max(MIN_STRENGTH, value)), 2)


def split_suggestions(text: str, valid_refs, limit: int = MAX_SUGGESTIONS) -> tuple:
    """(the prompt, [{ref, strength, reason}]), split at the last marker line."""
    lines = text.split("\n")
    at = next((i for i in range(len(lines) - 1, -1, -1) if _is_marker(lines[i])), None)
    if at is None:
        return text, []
    found = []
    seen = set()
    for line in lines[at + 1 :]:
        ref, strength, reason = [*line.split("|", 2), "", ""][:3]
        ref = _bare_ref(ref)
        if ref in seen or ref not in valid_refs:
            continue
        seen.add(ref)
        found.append(
            {
                "ref": ref,
                "strength": _strength(strength.strip()),
                "reason": reason.strip()[:MAX_REASON_CHARS].rstrip(),
            }
        )
        if len(found) == limit:
            break
    return "\n".join(lines[:at]).strip(), found


def split_question(text: str) -> str | None:
    """The question, when the reply starts with the marker; None when the reply is a prompt."""
    lines = text.split("\n")
    first = next((i for i, line in enumerate(lines) if line.strip()), None)
    if first is None or lines[first].strip(_MARKER_DECORATION).upper() != QUESTION_MARKER:
        return None
    rest = lines[first + 1 :]
    end = next((i for i, line in enumerate(rest) if _is_marker(line)), len(rest))
    return "\n".join(line.rstrip("\r") for line in rest[:end]).strip()


def _turns(raw) -> list:
    """The questions asked on the way to this write, each with the user's answer."""
    if raw is None:
        return []
    bad = PromptWriterError("Invalid questions and answers")
    if not isinstance(raw, list) or len(raw) > MAX_TURNS:
        raise bad
    turns = []
    for item in raw:
        question = item.get("question") if isinstance(item, dict) else None
        answer = item.get("answer") if isinstance(item, dict) else None
        if not isinstance(question, str) or not isinstance(answer, str):
            raise bad
        question, answer = question.strip(), answer.strip()
        if not question or not answer:
            raise bad
        turns.append({"question": question[:MAX_TURN_CHARS], "answer": answer[:MAX_TURN_CHARS]})
    return turns


# --- request handling (no aiohttp) -----------------------------------------


def _key_or_error(base_url: str, env, key_file, this_pc: bool = False) -> str | None:
    check_provider(base_url, key_file, this_pc=this_pc)
    key = key_for(base_url, env, key_file)
    if key is None and _host(base_url) in NANOGPT_HOSTS:
        raise PromptWriterError(
            f"No API key for {_host(base_url)}: save one under ⚙ in the Prompt Writer, "
            f"or set {NANOGPT_ENV}"
        )
    return key


def handle_models(
    base_url: str, refresh: bool, *, env, key_file, this_pc: bool = False, opener=_open
) -> dict:
    base_url = (base_url or DEFAULT_BASE_URL).strip()
    try:
        check_provider(base_url, key_file, this_pc=this_pc)
        key = key_for(base_url, env, key_file)  # NanoGPT's and a local list work without a key
        return {"models": list_models(base_url, api_key=key, refresh=refresh, opener=opener)}
    except PromptWriterError as exc:
        return {"error": str(exc)}


def handle_title(body: dict, *, env, key_file, this_pc: bool = False, opener=_open) -> dict:
    try:
        if not isinstance(body, dict):
            raise PromptWriterError("Invalid request")
        base_url = str(body.get("base_url") or DEFAULT_BASE_URL).strip()
        model_id = str(body.get("model") or "").strip()
        source = str(body.get("source") or "").strip()
        if not model_id:
            raise PromptWriterError("No title model set")
        if not source:
            raise PromptWriterError("Nothing to name")
        # "edit": the title of a version that changes another, named for the change.
        kind = "edit" if body.get("kind") == "edit" else "chat"
        system = EDIT_TITLE_SYSTEM if kind == "edit" else TITLE_SYSTEM
        key = _key_or_error(base_url, env, key_file, this_pc)
        title = make_title(base_url, model_id, source, api_key=key, opener=opener, system=system)
        if not title:
            raise PromptWriterError("The model returned no title")
        # Which kind it named: a browser can tell a server that knows edit titles from one that does not.
        return {"title": title, "kind": kind}
    except PromptWriterError as exc:
        return {"error": str(exc)}


def handle_system_prompt(name: str, settings: dict) -> dict:
    """The text of one system prompt, for reading it in the pop-up."""
    try:
        return {"name": name, "text": read_system_prompt(_settings_folder(settings), name)}
    except PromptWriterError as exc:
        return {"error": str(exc)}


def handle_system_prompts(settings: dict) -> dict:
    try:
        return {"names": system_prompt_names(_settings_folder(settings))}
    except PromptWriterError as exc:
        return {"error": str(exc)}


def _image_data_url(reference: str, image_path: Callable[[str], str | None]) -> str:
    bare = reference.split(" [")[0]
    if ".." in bare or bare.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", bare):
        raise PromptWriterError(f"Not a reference image name: {reference}")
    path = image_path(reference)
    if not path:
        raise PromptWriterError(f"Reference image not found: {reference}")
    mime = mimetypes.guess_type(path)[0] or "image/png"
    if not mime.startswith("image/"):
        raise PromptWriterError(f"Reference is not an image: {reference}")
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise PromptWriterError(f"Could not read reference image {reference}: {exc}") from None
    return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


def _reference_names(raw) -> list:
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(name, str) for name in raw):
        raise PromptWriterError("references must be a list of image names")
    names = [name.strip() for name in raw if name.strip()]
    if len(names) > MAX_REFERENCES:
        raise PromptWriterError(f"At most {MAX_REFERENCES} reference images, got {len(names)}")
    return names


_LOG_LOCK = threading.Lock()
# The writes running in threads, each until it ends.
_WORKERS: set = set()


def append_log(path: Path | None, entry: dict, rotate: bool = False) -> None:
    """One line of the request log, written at once. A request's line may move a full
    log aside to .1 first, so a request and its result stay in one file. A log that
    cannot be written is only warned about: it never stops a write."""
    if path is None:
        return
    stamp = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    line = json.dumps({"time": stamp, **entry}, ensure_ascii=False)
    path = Path(path)
    try:
        with _LOG_LOCK:
            path.parent.mkdir(parents=True, exist_ok=True)
            if rotate and path.is_file() and path.stat().st_size > LOG_MAX_BYTES:
                os.replace(path, path.with_name(path.name + ".1"))
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
                handle.flush()
    except OSError as exc:
        logger.warning("Prompt Writer: could not write the request log %s: %s", path, exc)


def _log_result(path, request_id: str, start: float, **fields) -> None:
    fields.setdefault("seconds", float(time.monotonic() - start))
    append_log(path, {"event": "result", "id": request_id, **fields})


@dataclass
class _WriteRequest:
    """A write request, checked."""

    base_url: str
    model_id: str
    idea: str
    previous: str | None
    temperature: float
    effort: str | None
    # The user's own system prompt as it was read for this write. The browser keeps
    # it with the version, so what a version was written with can be read later.
    system: str
    loras: dict | None
    turns: list
    references: list


def _temperature(raw) -> float:
    try:
        temperature = float(raw)
    except (TypeError, ValueError):
        temperature = DEFAULT_TEMPERATURE
    return min(2.0, max(0.0, temperature))


def _reasoning_effort(raw) -> str | None:
    effort = raw.strip().lower() if isinstance(raw, str) else ""
    return effort if effort in REASONING_LEVELS else None


def _read_write_request(body: dict, settings: dict) -> _WriteRequest:
    if not isinstance(body, dict):
        raise PromptWriterError("Invalid request")
    model_id = str(body.get("model") or "").strip()
    if not model_id:
        raise PromptWriterError("Choose a model first")
    idea = str(body.get("idea") or "").strip()
    previous = str(body.get("previous_result") or "")
    if not idea and not previous.strip():
        raise PromptWriterError("Type an idea first")
    return _WriteRequest(
        base_url=str(body.get("base_url") or DEFAULT_BASE_URL).strip(),
        model_id=model_id,
        idea=idea,
        previous=previous if previous.strip() else None,
        temperature=_temperature(body.get("temperature", DEFAULT_TEMPERATURE)),
        effort=_reasoning_effort(body.get("reasoning_effort")),
        system=read_system_prompt(_settings_folder(settings), str(body.get("system_prompt") or "")),
        loras=clean_loras(body.get("loras")),
        turns=_turns(body.get("turns")),
        references=_reference_names(body.get("references")),
    )


def _listed_model(base_url: str, model_id: str, api_key: str | None, opener) -> dict | None:
    """The provider's own entry for a model, for its prices; None when it lists none."""
    try:
        models = list_models(base_url, api_key=api_key, opener=opener)
    except PromptWriterError:
        return None
    return next((m for m in models if m["id"] == model_id), None)


def _request_entry(request_id: str, body: dict, asked: _WriteRequest) -> dict:
    """The log line of a write. Names only: never the key, never the images themselves."""
    return {
        "event": "request",
        "id": request_id,
        "chat": str(body.get("chat_id") or "") or None,
        "host": _host(asked.base_url),
        "model": asked.model_id,
        "system_prompt": str(body.get("system_prompt") or ""),
        "temperature": asked.temperature,
        "reasoning_effort": asked.effort,
        "idea": asked.idea,
        "previous_result": asked.previous,
        "images": asked.references,
        "turns": asked.turns,
        "loras": {
            "scope": str(body.get("lora_scope") or "off"),
            "available": len(asked.loras["available"]) if asked.loras else 0,
            "active": len(asked.loras["active"]) if asked.loras else 0,
        },
    }


def _reply(out: dict, loras: dict | None) -> dict:
    """What a finished write answers: the model's question, or its prompt and the LoRAs it suggests."""
    question = split_question(out["text"])
    if question is not None:
        if not question:
            raise PromptWriterError("The model returned no text")
        kept = ("reasoning", "seconds", "usage", "cost")
        return {"question": question, **{k: out[k] for k in kept}}
    if loras is None:
        return {**out, "suggestions": []}
    refs = {lora["ref"] for lora in loras["available"]}
    text, suggestions = split_suggestions(out["text"], refs, _suggestion_limit(loras))
    if not text.strip():
        raise PromptWriterError("The model returned no text")
    return {**out, "text": text, "suggestions": suggestions}


def handle_write(
    body: dict,
    *,
    env,
    key_file: Path | None,
    settings: dict,
    image_path: Callable[[str], str | None],
    this_pc: bool = False,
    opener=_open,
    on_delta=None,
    stopped=None,
    log_path: Path | None = None,
) -> dict:
    key = None
    request_id = None
    start = 0.0
    try:
        asked = _read_write_request(body, settings)
        images = [_image_data_url(name, image_path) for name in asked.references]
        key = _key_or_error(asked.base_url, env, key_file, this_pc)
        model = _listed_model(asked.base_url, asked.model_id, key, opener)
        request_id = uuid.uuid4().hex
        start = time.monotonic()
        append_log(log_path, _request_entry(request_id, body, asked), rotate=True)
        # Listing the models can take a while; a write stopped by then costs nothing.
        if stopped is not None and stopped():
            raise PromptWriterError("Stopped")
        # The LoRA rules carry the question rule; without them it stands alone.
        extra = (lora_instructions(asked.loras) if asked.loras else "") or QUESTION_RULE
        out = write(
            asked.base_url,
            asked.model_id,
            f"{asked.system.rstrip()}\n\n{extra}",
            asked.temperature,
            asked.idea,
            asked.previous,
            images,
            api_key=key,
            model=model,
            opener=opener,
            turns=asked.turns,
            on_delta=on_delta,
            stopped=stopped,
            reasoning_effort=asked.effort,
        )
        reply = _reply(out, asked.loras)
        outcome = "question" if "question" in reply else "text"
        _log_result(log_path, request_id, start, outcome=outcome, **reply)
        # After the log line: the log keeps the file's name, not its text on every line.
        return {**reply, "system_prompt_text": asked.system}
    except PromptWriterError as exc:
        message = _scrub(str(exc), key)
        outcome = "stopped" if message == "Stopped" else "error"
    except Exception as exc:
        # Not one of ours: the details go to the console, and the log still closes the request.
        logger.exception("Prompt Writer: the write failed")
        message = f"The write failed ({type(exc).__name__})"
        outcome = "error"
    if request_id:
        _log_result(log_path, request_id, start, outcome=outcome, error=message)
    return {"error": message}


# --- saved chats ------------------------------------------------------------
#
# All chats live in one file in the ComfyUI user folder, which every open page
# saves whole. Each page sends its copy here, and the copy on disk is merged
# with it chat by chat, so two tabs saving in any order lose nothing. The same
# rules are in mergeStores in web/prompt_chats.js, which the page uses when it
# talks to a server without this route.

CHATS_FILE_NAME = "warp_studio_prompt_chats.json"
CHATS_STORE_VERSION = 1
# How long a deleted chat's id is kept, so that a tab still holding the chat
# does not bring it back when it saves. A tab open longer than this could.
TOMBSTONE_MS = 60 * 24 * 3600 * 1000
_CHATS_LOCK = threading.Lock()


def _finite_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def is_chat_store(raw) -> bool:
    """A chat file this version can read; the same test as isStore in prompt_chats.js."""
    version = raw.get("version") if isinstance(raw, dict) else None
    return (
        _finite_number(version)
        and version == CHATS_STORE_VERSION
        and isinstance(raw.get("chats"), list)
    )


def _rev(chat: dict) -> float:
    """Which copy of a chat is newer. Chats saved before revisions count as the oldest."""
    rev = chat.get("rev")
    return rev if _finite_number(rev) and rev > 0 else 0


def _tombstones(raw) -> dict:
    if not isinstance(raw, dict):
        return {}
    return {k: v for k, v in raw.items() if isinstance(k, str) and k and _finite_number(v)}


def merge_chat_stores(current: dict, incoming: dict, now_ms: float) -> dict:
    """Both stores' chats, the newer copy of each, minus those deleted after their last change.

    Chats are kept as they are: only `id` and `rev` are read, so a field this
    version does not know is not lost. A tie keeps the copy already on disk.
    """
    deleted = {}
    for store in (current, incoming):
        for chat_id, at in _tombstones(store.get("deleted")).items():
            deleted[chat_id] = max(deleted.get(chat_id, at), at)
    newest = {}
    for store in (current, incoming):
        for chat in store.get("chats") or []:
            if not isinstance(chat, dict) or not isinstance(chat.get("id"), str) or not chat["id"]:
                continue
            held = newest.get(chat["id"])
            if held is None or _rev(chat) > _rev(held):
                newest[chat["id"]] = chat
    chats = []
    for chat_id, chat in newest.items():
        if chat_id in deleted:
            if deleted[chat_id] >= _rev(chat):
                continue
            # Changed after it was deleted elsewhere: the change wins.
            del deleted[chat_id]
        chats.append(chat)
    deleted = {k: v for k, v in deleted.items() if v >= now_ms - TOMBSTONE_MS}
    return {"version": CHATS_STORE_VERSION, "chats": chats, "deleted": deleted}


def _replace_file(path: Path, text: str) -> None:
    """Write text to path all at once: a reader sees the old file or the new one, never half."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # A name of its own, so two writers never share a temporary file.
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                # Windows refuses while another reader (ComfyUI serving the file) has it open.
                if attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def save_chats(path: Path, incoming, now_ms: float) -> dict:
    """Merge a page's chats into the file under a lock, and return what the file now holds."""
    if not is_chat_store(incoming):
        raise PromptWriterError("Not a chat file this version can read")
    path = Path(path)
    with _CHATS_LOCK:
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            current = {"version": CHATS_STORE_VERSION, "chats": []}
        else:
            try:
                current = json.loads(raw)
            except ValueError:
                current = None
            # Never written over: it may be a newer version's, or need repair by hand.
            if not is_chat_store(current):
                raise PromptWriterError(
                    f"{path.name} is not a chat file this version can read, so it was left as it is"
                )
        merged = merge_chat_stores(current, incoming, now_ms)
        _replace_file(path, json.dumps(merged, ensure_ascii=False, separators=(",", ":")))
    return merged


def _comfy_chats_file(request) -> str | None:
    """Where ComfyUI's own /userdata route keeps the chat file for the user of this request."""
    from server import PromptServer  # type: ignore

    return PromptServer.instance.user_manager.get_request_user_filepath(request, CHATS_FILE_NAME)


# --- aiohttp routes ---------------------------------------------------------


def _key_names(base_url: str) -> frozenset:
    """The names a key for ``base_url`` is saved under."""
    check_url(base_url)
    return NANOGPT_HOSTS if _host(base_url) in NANOGPT_HOSTS else frozenset({_key_name(base_url)})


def save_key(key_file: Path, base_url: str, key: str) -> dict:
    """Store (or, with an empty key, remove) the key for base_url's host. Never returns it."""
    names = _key_names(base_url)
    key = (key or "").strip()
    if any(ch.isspace() for ch in key):
        raise PromptWriterError("An API key cannot contain spaces or line breaks")
    key_file = Path(key_file)
    try:
        data = json.loads(key_file.read_bytes())
    except FileNotFoundError:
        data = {}
    except ValueError:
        data = None
    if not isinstance(data, dict):
        # Never written over: it holds the keys of every other provider.
        raise PromptWriterError(
            f"{key_file} is not valid JSON, so the key was not saved. Repair or delete that file."
        )
    replaced = names | {_host(base_url)}  # this PC's own address without a port, as up to 1.3.0
    data = {
        k: v for k, v in data.items() if not (isinstance(k, str) and k.strip().lower() in replaced)
    }
    if key:
        for name in sorted(names):
            data[name] = key
    _replace_file(key_file, json.dumps(data, indent=2))
    return {"set": bool(key)}


def key_status(base_url: str, *, env, key_file) -> dict:
    """Whether a key exists for base_url's host, and where it comes from. Never the key."""
    try:
        names = _key_names(base_url)
    except PromptWriterError as exc:
        return {"error": str(exc)}
    host = _host(base_url)
    in_file = key_for(base_url, {}, key_file) is not None
    in_env = host in NANOGPT_HOSTS and bool(env.get(NANOGPT_ENV))
    source = "settings" if in_file else ("environment" if in_env else None)
    return {"set": bool(source), "source": source, "host": sorted(names)[0]}


async def _sent(request):
    """The JSON a request holds."""
    try:
        return await request.json()
    except Exception:
        raise PromptWriterError("Invalid request body") from None


async def _sent_fields(request) -> dict:
    body = await _sent(request)
    if not isinstance(body, dict):
        raise PromptWriterError("Invalid request body")
    return body


async def _pass_on(events: asyncio.Queue, request, response) -> None:
    """Send each event as one line of JSON, up to the "done" one or until the browser is gone."""
    while True:
        try:
            event = await asyncio.wait_for(events.get(), 1.0)
        except asyncio.TimeoutError:
            # Nothing to write while the model thinks in silence: is the browser still there?
            if request.transport is None or request.transport.is_closing():
                return
            continue
        await response.write((json.dumps(event) + "\n").encode("utf-8"))
        if event["type"] == "done":
            await response.write_eof()
            return


class _LlmRoutes:
    """The handlers of the /warp-studio/llm routes (see ``register``)."""

    def __init__(
        self, web, user_dir, settings_loader, image_path, chats_path, this_pc_rejection
    ) -> None:
        self.web = web
        self.settings_loader = settings_loader
        self.image_path = image_path
        self.chats_path = chats_path
        self.this_pc_rejection = this_pc_rejection
        self.key_file = Path(user_dir) / KEY_FILE_NAME
        self.log_path = Path(user_dir) / LOG_FILE_NAME
        self.folder_file = Path(user_dir) / FOLDER_FILE_NAME

    def _elsewhere(self, request) -> str | None:
        """Why ``request`` is not from this PC, or None."""
        if self.this_pc_rejection is None:
            return ELSEWHERE_ERROR
        return self.this_pc_rejection(request)

    def _here(self, request) -> bool:
        return self._elsewhere(request) is None

    async def _settings(self, request) -> dict:
        this_pc = self._here(request)
        settings = await asyncio.to_thread(self.settings_loader, request)
        return await asyncio.to_thread(
            prompt_settings, settings, this_pc=this_pc, folder_file=self.folder_file
        )

    def _chats_file(self, request) -> Path:
        try:
            path = self.chats_path(request)
        except Exception as exc:
            # ComfyUI with several users names an unknown one this way.
            raise PromptWriterError(f"No chat file for this user ({exc})") from None
        if not path:
            raise PromptWriterError("No chat file for this user")
        return Path(path)

    async def chats(self, request):
        try:
            body = await _sent(request)
            path = self._chats_file(request)
            merged = await asyncio.to_thread(save_chats, path, body, time.time() * 1000)
        except (PromptWriterError, OSError) as exc:
            return self.web.json_response({"error": str(exc)})
        return self.web.json_response({"store": merged})

    async def models(self, request):
        out = await asyncio.to_thread(
            handle_models,
            request.query.get("base_url", "") or DEFAULT_BASE_URL,
            request.query.get("refresh") == "1",
            env=os.environ,
            key_file=self.key_file,
            this_pc=self._here(request),
        )
        return self.web.json_response(out)

    async def key_status(self, request):
        base_url = request.query.get("base_url", "") or DEFAULT_BASE_URL
        out = await asyncio.to_thread(key_status, base_url, env=os.environ, key_file=self.key_file)
        return self.web.json_response(out)

    async def save_key(self, request):
        # Which hosts may get prompts and pictures, and with what key: this PC decides.
        refused = self._elsewhere(request)
        if refused:
            return self.web.json_response({"error": refused}, status=403)
        key = ""
        try:
            body = await _sent_fields(request)
            key = str(body.get("key") or "")
            base_url = str(body.get("base_url") or DEFAULT_BASE_URL)
            out = await asyncio.to_thread(save_key, self.key_file, base_url, key)
        except (PromptWriterError, OSError) as exc:
            return self.web.json_response({"error": _scrub(str(exc), key)})
        return self.web.json_response(out)

    async def prompt_folder(self, request):
        # Which folder system prompts are read from: this PC decides.
        refused = self._elsewhere(request)
        if refused:
            return self.web.json_response({"error": refused}, status=403)
        try:
            folder = str((await _sent_fields(request)).get("folder") or "")
            out = await asyncio.to_thread(save_prompt_folder, self.folder_file, folder)
        except (PromptWriterError, OSError) as exc:
            return self.web.json_response({"error": str(exc)})
        return self.web.json_response(out)

    async def system_prompt(self, request):
        settings = await self._settings(request)
        name = request.query.get("name", "")
        return self.web.json_response(await asyncio.to_thread(handle_system_prompt, name, settings))

    async def system_prompts(self, request):
        settings = await self._settings(request)
        return self.web.json_response(await asyncio.to_thread(handle_system_prompts, settings))

    async def title(self, request):
        try:
            body = await _sent(request)
        except PromptWriterError as exc:
            return self.web.json_response({"error": str(exc)})
        out = await asyncio.to_thread(
            handle_title,
            body,
            env=os.environ,
            key_file=self.key_file,
            this_pc=self._here(request),
        )
        return self.web.json_response(out)

    async def write(self, request):
        """One JSON object per line: {"type": "delta", thinking, text, tokens} while the
        model answers, then {"type": "done", ...} with what ``handle_write`` returns."""
        try:
            body = await _sent(request)
        except PromptWriterError as exc:
            return self.web.json_response({"error": str(exc)})
        this_pc = self._here(request)
        settings = await self._settings(request)
        loop = asyncio.get_running_loop()
        events = asyncio.Queue()
        stop = threading.Event()

        def send(event):
            loop.call_soon_threadsafe(events.put_nowait, event)

        def piece(thinking, text, tokens, retract=False):
            event = {"type": "delta", "thinking": thinking, "text": text, "tokens": tokens}
            # The text sent so far was thinking after all: the page moves it there first.
            if retract:
                event["retract"] = True
            send(event)

        def work():
            # handle_write answers every failure itself, so the stream always ends with its done line.
            out = handle_write(
                body,
                env=os.environ,
                key_file=self.key_file,
                settings=settings,
                image_path=self.image_path,
                this_pc=this_pc,
                on_delta=piece,
                stopped=stop.is_set,
                log_path=self.log_path,
            )
            send({"type": "done", **out})

        response = self.web.StreamResponse(
            headers={"Content-Type": "application/x-ndjson", "Cache-Control": "no-cache"}
        )
        await response.prepare(request)
        # Held until it ends, so the task cannot be collected while the write runs.
        worker = asyncio.ensure_future(asyncio.to_thread(work))
        _WORKERS.add(worker)
        worker.add_done_callback(_WORKERS.discard)
        try:
            await _pass_on(events, request, response)
        except ConnectionError:
            pass  # the browser stopped the write
        finally:
            stop.set()
        return response


def register(
    routes,
    web,
    *,
    user_dir: str,
    settings_loader,
    image_path,
    guard,
    chats_path=None,
    this_pc_rejection=None,
) -> None:
    """Attach the /warp-studio/llm routes. Blocking work runs in a thread.

    ``guard`` wraps every handler. It refuses requests that did not come from the
    ComfyUI page (see comfy_updater/request_guard.py), so no other web page the
    user has open can save a key or have a prompt or picture sent anywhere.

    ``this_pc_rejection(request)`` says why a request is not from the PC running
    ComfyUI, or None (request_guard.this_pc_rejection). Only this PC may save a key,
    use this PC's own address without one, or choose the system prompt folder.
    Without it, every request counts as from another device.

    ``chats_path(request)`` is the chat file of the request's user; by default
    the one ComfyUI's /userdata route reads, so the page can still read it there.
    """
    llm = _LlmRoutes(
        web,
        user_dir,
        settings_loader,
        image_path,
        chats_path or _comfy_chats_file,
        this_pc_rejection,
    )
    routes.post("/warp-studio/llm/chats")(guard(llm.chats))
    routes.get("/warp-studio/llm/models")(guard(llm.models))
    routes.get("/warp-studio/llm/key_status")(guard(llm.key_status))
    routes.post("/warp-studio/llm/key")(guard(llm.save_key))
    routes.post("/warp-studio/llm/prompt_folder")(guard(llm.prompt_folder))
    routes.get("/warp-studio/llm/system_prompt")(guard(llm.system_prompt))
    routes.get("/warp-studio/llm/system_prompts")(guard(llm.system_prompts))
    routes.post("/warp-studio/llm/title")(guard(llm.title))
    routes.post("/warp-studio/llm/write")(guard(llm.write))
