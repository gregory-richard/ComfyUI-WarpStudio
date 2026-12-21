"""Persistence for the model renamer: remembered decisions, base codes, AI answers, rename journal,
last dry run, rename log."""

from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import threading
from typing import Any, Iterable, Optional
import uuid

from .base_types import all_types, type_of
from .naming_scheme import format_part
from .sidecar import quarantine_corrupt_file, retry_while_held, write_json

DECISIONS_FILENAME = "rename_decisions.json"
BASE_CODES_FILENAME = "base_codes.json"
NAMING_CACHE_FILENAME = "naming_cache.json"
RENAME_JOURNAL_FILENAME = "rename_journal.json"
RENAME_JOURNAL_DONE_FILENAME = "rename_journal.done.jsonl"
LAST_DRY_RUN_FILENAME = "last_dry_run.json"
RENAME_LOG_FILENAME = "rename_log.jsonl"

BASE_CODES_BACKUP_FILENAME = "base_codes.before-types.json"
BASE_CODES_VERSION = 2

_TRAILING_TAG = re.compile(r"\(([^()]*)\)\s*$")


class _JsonStore:
    """Same load rules as ArchivedUpdateStore: corrupt files are moved aside, unreadable ones go read-only."""

    def __init__(self, path: Path, what: str) -> None:
        self.path = path
        self._what = what
        self._lock = threading.Lock()
        self._writable = True

    def _read(self) -> Optional[dict]:
        """The parsed file, or None when it is missing, corrupt (quarantined) or unreadable."""
        if not self.path.is_file():
            return None
        try:
            # Bytes let json detect UTF-8 with or without a BOM, UTF-16 and UTF-32.
            payload = json.loads(self.path.read_bytes())
        except OSError as exc:
            # Saving would replace the unread file with this session's empty data.
            self._writable = False
            print(
                f"Civitai updater: could not read {self.path} ({exc}); {self._what} are unavailable "
                "and changes to them will not be saved until ComfyUI is restarted."
            )
            return None
        except ValueError as exc:
            backup = quarantine_corrupt_file(self.path)
            print(
                f"Civitai updater: {self.path} is not valid JSON ({exc}). "
                f"It was moved to {backup}; starting empty."
            )
            return None
        return payload if isinstance(payload, dict) else None

    def _write(self, payload: dict) -> None:
        if self._writable:
            write_json(self.path, payload)


def _as_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _code_map(value: Any) -> dict[str, str]:
    return {str(base): code for base, code in _as_dict(value).items() if isinstance(code, str) and code}


def _clean(value: Any) -> str:
    return str(value if value is not None else "").strip()


class DecisionStore(_JsonStore):
    """Naming choices the user made or applied; they win over the AI."""

    def __init__(self, data_dir: Path) -> None:
        super().__init__(data_dir / DECISIONS_FILENAME, "remembered rename decisions")
        self._put_off = False  # inside saved_once
        self._unsaved = False
        payload = _as_dict(self._read())
        self._models: dict[str, dict] = {}
        for model_id, record in _as_dict(payload.get("models")).items():
            cleaned = _model_record(record)
            if cleaned:
                self._models[str(model_id)] = cleaned
        self._versions: dict[str, dict] = {}
        for version_id, record in _as_dict(payload.get("versions")).items():
            version = _as_dict(record).get("version")
            if isinstance(version, str):  # "" is a valid decision: no version part
                self._versions[str(version_id)] = {"version": version}
        self._files: dict[str, dict] = {}
        for file_key, record in _as_dict(payload.get("files")).items():
            cleaned = _file_record(record)
            if cleaned:
                self._files[str(file_key)] = cleaned
        self._save()

    @contextmanager
    def saved_once(self):
        """Many decisions, written once at the end: every write is the whole file."""
        self._put_off = True
        try:
            yield
        finally:
            with self._lock:
                self._put_off = False
                if self._unsaved:
                    self._save()

    def _save(self) -> None:
        self._unsaved = self._put_off
        if self._put_off:
            return
        self._write(
            {
                "models": {key: record for key, record in sorted(self._models.items()) if record},
                "versions": dict(sorted(self._versions.items())),
                "files": {key: record for key, record in sorted(self._files.items()) if record},
            }
        )

    def model(self, model_id: str | int) -> dict:
        with self._lock:
            return dict(self._models.get(_clean(model_id), {}))

    def set_model(
        self,
        model_id: str | int,
        *,
        title: Optional[str] = None,
        creator: Optional[str] = None,
        locked: Optional[bool] = None,
    ) -> None:
        key = _clean(model_id)
        if not key:
            return
        with self._lock:
            record = dict(self._models.get(key, {}))
            if title is not None:
                record["title"] = title
            if creator is not None:
                record["creator"] = creator
            if locked is not None:
                record["locked"] = bool(locked)
            self._models[key] = record
            self._save()

    def version(self, version_id: str | int) -> Optional[str]:
        with self._lock:
            return self._versions.get(_clean(version_id), {}).get("version")

    def set_version(self, version_id: str | int, version: str) -> None:
        key = _clean(version_id)
        if not key:
            return
        with self._lock:
            self._versions[key] = {"version": version}
            self._save()

    def file(self, file_key: str) -> dict:
        with self._lock:
            return dict(self._files.get(_clean(file_key), {}))

    def set_file(
        self, file_key: str, *, version: Optional[str] = None, keep: Optional[bool] = None, tag: Optional[str] = None
    ) -> None:
        """``tag``: for a file whose name ends in an old code two types shared, the tag you picked for it,
        or "" to keep it as it is (``rename_folders.plan_moves``)."""
        key = _clean(file_key)
        if not key:
            return
        with self._lock:
            record = dict(self._files.get(key, {}))
            if version is not None:
                record["version"] = version
            if keep is not None:
                record["keep"] = bool(keep)
            if tag is not None:
                record["tag"] = tag
            self._files[key] = record
            self._save()

    def forget_tag(self, file_key: str) -> None:
        """Ask again on a file you picked a tag for (or kept as it is): it waits for you to decide again."""
        key = _clean(file_key)
        with self._lock:
            if key not in self._files or "tag" not in self._files[key]:
                return
            record = {name: value for name, value in self._files[key].items() if name != "tag"}
            if record:
                self._files[key] = record
            else:
                self._files.pop(key)
            self._save()

    def lock_applied(
        self,
        model_id: str | int,
        title: str,
        creator: str,
        versions: dict[str, str],
        files: dict[str, str],
    ) -> None:
        """Record the names a rename just applied so later runs and downloads reuse them."""
        key = _clean(model_id)
        if not key:
            return
        with self._lock:
            self._models[key] = {"title": title, "creator": creator, "locked": True}
            for version_id, version in versions.items():
                self._versions[_clean(version_id)] = {"version": version}
            for file_key, version in files.items():
                record = dict(self._files.get(_clean(file_key), {}))
                record["version"] = version
                self._files[_clean(file_key)] = record
            self._save()

    def lock_own_names(self, file_keys: Iterable[str]) -> None:
        """Remember that these files keep the name now on disk (their own, which an Apply kept): later
        runs keep it whatever the model's name or the naming model says. Never the model's name."""
        self._set_own_names(file_keys, True)

    def forget_own_names(self, file_keys: Iterable[str]) -> None:
        """A name you typed for these files (their model's or version's) replaces their own."""
        self._set_own_names(file_keys, False)

    def _set_own_names(self, file_keys: Iterable[str], own: bool) -> None:
        with self._lock:
            changed = False
            for file_key in file_keys:
                key = _clean(file_key)
                if not key or (self._files.get(key, {}).get("ownName") is True) == own:
                    continue
                record = dict(self._files.get(key, {}))
                if own:
                    record["ownName"] = True
                else:
                    record.pop("ownName", None)
                self._files[key] = record
                changed = True
            if changed:
                self._save()

    def ask_again(self, model_id: str | int, version_ids: list[str], file_keys: list[str]) -> None:
        """Forget a model's decisions and lock so the AI derives its names afresh."""
        with self._lock:
            self._models.pop(_clean(model_id), None)
            for version_id in version_ids:
                self._versions.pop(_clean(version_id), None)
            for file_key in file_keys:
                self._files.pop(_clean(file_key), None)
            self._save()


def _model_record(record: Any) -> dict:
    record = _as_dict(record)
    cleaned: dict = {}
    for field in ("title", "creator"):
        if isinstance(record.get(field), str):
            cleaned[field] = record[field]
    if isinstance(record.get("locked"), bool):
        cleaned["locked"] = record["locked"]
    return cleaned


def _file_record(record: Any) -> dict:
    record = _as_dict(record)
    cleaned: dict = {}
    if isinstance(record.get("version"), str):
        cleaned["version"] = record["version"]
    if isinstance(record.get("keep"), bool):
        cleaned["keep"] = record["keep"]
    if record.get("ownName") is True:
        cleaned["ownName"] = True
    if isinstance(record.get("tag"), str):
        cleaned["tag"] = record["tag"]
    return cleaned


class BaseCodeStore(_JsonStore):
    """The tag each Civitai baseModel carries in file names, e.g. "Krea 2" -> "krea-2".

    A tag comes from a hand-typed override first, then the base type table, then
    what was learned earlier (the AI's accepted code or a seeded one).
    """

    def __init__(self, data_dir: Path) -> None:
        super().__init__(data_dir / BASE_CODES_FILENAME, "base-model codes")
        payload = _as_dict(self._read())
        self._codes = _code_map(payload.get("codes"))
        self._overrides = _code_map(payload.get("overrides"))
        self._seeded = payload.get("seeded") is True
        seen = payload.get("seen")
        self._seen: set[str] = {base for base in seen if isinstance(base, str) and base} if isinstance(seen, list) else set()
        if payload and "version" not in payload:
            self._back_up_legacy_file()
        self._save()

    def _back_up_legacy_file(self) -> None:
        backup = self.path.with_name(BASE_CODES_BACKUP_FILENAME)
        if backup.exists():
            return
        try:
            backup.write_bytes(self.path.read_bytes())
        except OSError as exc:
            print(f"Civitai updater: could not back up {self.path} ({exc})")

    def _save(self) -> None:
        self._write(
            {
                "version": BASE_CODES_VERSION,
                "codes": dict(sorted(self._codes.items())),
                "overrides": dict(sorted(self._overrides.items())),
                "seen": sorted(self._seen),
                "seeded": self._seeded,
            }
        )

    def _resolve(self, base_model: str) -> Optional[str]:
        override = self._overrides.get(base_model)
        if override:
            return override
        base_type = type_of(base_model)
        if base_type is not None:
            return base_type.tag
        return self._codes.get(base_model)

    def code(self, base_model: str) -> Optional[str]:
        with self._lock:
            return self._resolve(base_model)

    def learn(self, base_model: str, code: str) -> None:
        """Keep a tag the AI proposed and the user accepted, or a seeded one."""
        with self._lock:
            self._codes[base_model] = code
            self._save()

    def override(self, base_model: str, code: str) -> None:
        """Keep a tag typed by hand; it beats the table."""
        with self._lock:
            self._overrides[base_model] = code
            self._save()

    def all(self) -> dict[str, str]:
        """The tag of every base in the table, learned or overridden."""
        with self._lock:
            bases = {name for base_type in all_types() for name in base_type.bases}
            bases.update(self._codes)
            bases.update(self._overrides)
            return {base: self._resolve(base) for base in sorted(bases)}

    def met(self) -> dict[str, str]:
        """The tags of the bases this library has met: seen, learned or overridden ones only."""
        with self._lock:
            return {base: self._resolve(base) for base in sorted({*self._codes, *self._overrides, *self._seen})}

    def raw_codes(self) -> dict[str, str]:
        """Learned and hand-typed codes as stored, before the table is consulted."""
        with self._lock:
            return {**self._codes, **self._overrides}

    def _now(self) -> dict[str, str]:
        """{base model the library knows: the tag it carries now}. Call with the lock held."""
        return {base: self._resolve(base) or "" for base in {*self._codes, *self._overrides, *self._seen}}

    def current_tags(self) -> dict[str, str]:
        """{tag, lowercased: the tag as names carry it (``format_part``)} for every tag a base carries
        now: the table's types', and the tags of the bases this library knows. Never an old code."""
        with self._lock:
            tags = {base_type.tag.lower(): format_part(base_type.tag) for base_type in all_types()}
            tags.update((tag.lower(), format_part(tag)) for tag in self._now().values() if tag)
            return tags

    def old_codes(self) -> dict[str, set[str]]:
        """{a code learned before the table that no base carries any more, lowercased: the tags its
        bases carry now, as names carry them}: "zit" -> {"z-image-turbo"}; a code two types shared
        names both ("flux2k9b" -> the Klein 9B and 9B-base tags). A code that is still a tag
        ("pony", NoobAI's old code and Pony's tag) is no old code."""
        current = self.current_tags()
        with self._lock:
            now = self._now()
            old: dict[str, set[str]] = {}
            for base, code in self._codes.items():
                key = code.lower()
                if key not in current and now.get(base):
                    old.setdefault(key, set()).add(format_part(now[base]))
            return old

    def meet(self, bases: Iterable[str]) -> None:
        """Remember bases this library has files or versions of; saved only when the list grows."""
        with self._lock:
            new = {base for base in bases if isinstance(base, str) and base.strip()} - self._seen
            if new:
                self._seen.update(new)
                self._save()

    def seed(self, pairs: list[tuple[str, str]]) -> None:
        """Once only: take each base's most common trailing "(tag)" from the current file stems."""
        with self._lock:
            if self._seeded:
                return
            counts: dict[str, Counter] = {}
            for base_model, stem in pairs:
                match = _TRAILING_TAG.search(stem or "")
                tag = match.group(1).strip() if match else ""
                if base_model and tag:
                    counts.setdefault(base_model, Counter())[tag] += 1
            for base_model, counter in counts.items():
                # Ties go to the tag seen first.
                self._codes.setdefault(base_model, counter.most_common(1)[0][0])
            self._seeded = True
            self._save()


class AnswerCache(_JsonStore):
    """AI naming answers keyed by model id and a hash of the AI's inputs."""

    def __init__(self, data_dir: Path) -> None:
        super().__init__(data_dir / NAMING_CACHE_FILENAME, "cached naming answers")
        payload = _as_dict(self._read())
        self._answers: dict[str, dict] = {
            str(key): answer
            for key, answer in _as_dict(payload.get("answers")).items()
            if isinstance(answer, dict)
        }
        self._save()

    def _save(self) -> None:
        self._write({"answers": dict(sorted(self._answers.items()))})

    @staticmethod
    def key(model_id: str | int, payload: dict) -> str:
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
        return f"{_clean(model_id)}:{digest}"

    def get(self, key: str) -> Optional[dict]:
        with self._lock:
            answer = self._answers.get(key)
            return dict(answer) if answer is not None else None

    def put(self, key: str, answer: dict) -> None:
        with self._lock:
            self._answers[key] = dict(answer)
            self._save()

    def drop(self, key: str) -> None:
        with self._lock:
            if self._answers.pop(key, None) is not None:
                self._save()

    def drop_model(self, model_id: str | int) -> None:
        prefix = f"{_clean(model_id)}:"
        with self._lock:
            self._answers = {key: answer for key, answer in self._answers.items() if not key.startswith(prefix)}
            self._save()


def _journal_step(step: dict) -> dict:
    """The fields recovery reads. A deletion's ``delete`` (no kept copy to compare
    with), a rename's ``suffix`` (its temporary name) and ``madeFolder`` (its folder
    did not exist before the run: undo may remove it) go along when present."""
    saved = {"kind": step.get("kind"), "from": step.get("from"), "to": step.get("to"), "entry": step.get("entry")}
    for name in ("delete", "suffix", "madeFolder"):
        if name in step:
            saved[name] = step[name]
    saved["done"] = False
    return saved


class RenameJournal(_JsonStore):
    """Every planned step of a rename run, written before the first one, for crash recovery.

    Two files. The plan (thousands of steps, written compact) is written once and
    synced, so a power loss cannot leave an empty journal behind renamed files.
    The steps done since are appended to the other, one synced line per entry:
    ``{"runId", "seq", "done": [index…], "applied": [index…], "back": [index…]}``
    (see ``mark_done_many``). A line counts only for the plan of the same ``runId``
    and ``seq``, so the plan is always changed first and a left-over marks file
    means nothing. A line cut short is ignored: its entry is then moved but not
    marked, as when the run stops just before the mark. 1.3.1 kept the marks in
    the plan's own steps, without a ``seq``; they are still read there.
    """

    def _write(self, payload: dict, *, durable: bool = False) -> None:
        if self._writable:
            write_json(self.path, payload, compact=True, durable=durable)

    def __init__(self, data_dir: Path) -> None:
        super().__init__(data_dir / RENAME_JOURNAL_FILENAME, "the rename journal")
        self._done_path = data_dir / RENAME_JOURNAL_DONE_FILENAME
        self._marks = 0  # the number of the newest mark
        self._cut_short = True  # the marks file may end inside a line: the next one starts with a line break
        payload = self._read()
        self._data: Optional[dict] = None
        if payload is not None and isinstance(payload.get("steps"), list):
            steps = [dict(step, done=step.get("done") is True) for step in payload["steps"] if isinstance(step, dict)]
            seq = payload.get("seq")
            data = {
                "runId": str(payload.get("runId") or ""),
                "seq": seq if isinstance(seq, int) else 0,
                "startedAt": str(payload.get("startedAt") or ""),
                "dryRunJobId": str(payload.get("dryRunJobId") or ""),
                "steps": steps,
            }
            if self._read_marks(data):
                self._data = data

    def _read_marks(self, data: dict) -> bool:
        """Mark the plan's steps from the marks file. False when it is there but cannot be read."""
        try:
            raw = retry_while_held(self._done_path.read_bytes)
        except FileNotFoundError:
            raw = b""
        except OSError as exc:
            # Without its marks, a run half done would look not started.
            self._writable = False
            print(
                f"Civitai updater: could not read {self._done_path} ({exc}); an interrupted rename "
                "cannot be finished or undone until ComfyUI is restarted."
            )
            return False
        self._marks = max((step["mark"] for step in data["steps"] if isinstance(step.get("mark"), int)), default=0)
        for line in raw.split(b"\n"):
            try:
                mark = _as_dict(json.loads(line))
            except ValueError:
                continue
            if (mark.get("runId"), mark.get("seq")) == (data["runId"], data["seq"]):
                self._mark(data["steps"], mark)
        return True

    def _mark(self, steps: list[dict], mark: dict) -> None:
        """Apply one line of marks. A step's ``mark`` numbers its last one: in a swap the newest tells whose file is where."""
        self._marks += 1

        def marked(name: str) -> Iterable[dict]:
            indices = mark.get(name)
            for index in indices if isinstance(indices, list) else ():
                if isinstance(index, int) and 0 <= index < len(steps):
                    yield steps[index]

        for step in marked("done"):
            step["done"] = True
        for step in marked("applied"):
            step.update(applied=True, mark=self._marks)
        for step in marked("back"):
            step.pop("applied", None)
            step.update(done=False, mark=self._marks)

    def _append_mark(self, mark: dict) -> None:
        if not self._writable:
            return
        line = {"runId": self._data["runId"], "seq": self._data["seq"], **mark}
        text = json.dumps(line, separators=(",", ":")).encode("ascii") + b"\n"
        with retry_while_held(lambda: open(self._done_path, "ab")) as handle:
            handle.write(b"\n" + text if self._cut_short else text)
            self._cut_short = True
            handle.flush()
            os.fsync(handle.fileno())
        self._cut_short = False

    def _drop_marks(self) -> None:
        """Once the plan they belong to is replaced or gone; should they stay, they count for no other."""
        try:
            _remove(self._done_path)
        except OSError:
            pass

    def begin(self, steps: list[dict], dry_run_job_id: str = "") -> str:
        with self._lock:
            if not self._writable:
                # Renaming without a journal would leave no way to finish or undo a crashed run.
                raise OSError(f"{self.path} could not be read, so a rename run cannot be journaled")
            run_id = uuid.uuid4().hex
            self._data = {
                "runId": run_id,
                "seq": 0,
                "startedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                # For the rename log, when "finish" completes the run after a restart.
                "dryRunJobId": str(dry_run_job_id or ""),
                "steps": [_journal_step(step) for step in steps],
            }
            self._write(self._data, durable=True)
            self._drop_marks()
            return run_id

    def mark_done_many(
        self, indices: Iterable[int], *, applied: bool = False, applied_to: Iterable[int] = (), back: Iterable[int] = ()
    ) -> None:
        """Mark several steps done with one write (a whole entry at once).

        ``applied``: the entry went through, so its files are under their new names
        (a removal's file is in the Recycle Bin). ``applied_to``: only these steps
        did, whether or not they are among the done ones. "Done" alone also covers
        an entry given up and put back, or a removal given up with its file still
        there; undo tells them apart. ``back``: these steps' files are under their
        old names again, neither done nor applied.
        """
        with self._lock:
            if self._data is None:
                raise IndexError("no rename run is journaled")
            done = list(indices)
            mark = {"done": done, "applied": done if applied else sorted(set(applied_to))}
            if back:
                mark["back"] = sorted(set(back))
            if any(mark.values()):
                self._mark(self._data["steps"], mark)
                self._append_mark(mark)

    def keep_only(self, indices: list[int], unapplied: Iterable[int] = ()) -> None:
        """Drop every step but these (left open), keeping the run id; one write.

        Steps in ``unapplied`` were put back under their old names: they lose ``applied``.
        """
        with self._lock:
            if self._data is None:
                raise IndexError("no rename run is journaled")
            steps = self._data["steps"]
            back = set(unapplied)
            kept = []
            for index in indices:
                step = dict(steps[index], done=False)
                if index in back:
                    step.pop("applied", None)
                kept.append(step)
            # The steps have other indices now: marks made for the old ones must not count.
            self._data.update(steps=kept, seq=self._data["seq"] + 1)
            self._write(self._data, durable=True)
            self._drop_marks()

    def pending(self) -> Optional[dict]:
        with self._lock:
            if self._data is None or all(step["done"] for step in self._data["steps"]):
                return None
            return json.loads(json.dumps(self._data))

    def clear(self) -> None:
        with self._lock:
            self._data = None
            if self._writable:
                # The plan first: without its marks it would look not started.
                _remove(self.path)
                self._drop_marks()


def _remove(path: Path) -> None:
    try:
        retry_while_held(lambda: os.unlink(path))
    except FileNotFoundError:
        pass


class RenameLog:
    """Every file the renamer moved, one JSON line per step, appended for good.

    The journal is cleared after each run; this keeps the record, so copies of
    the same files elsewhere (an archive disk) can be renamed to match. A line:
    ``{"time", "runId", "dryRunJobId", "kind": "rename"|"trash"|"undo", "from", "to"}``
    (a trash step's ``to`` is the kept copy's file). Writing it never fails a run.
    """

    def __init__(self, data_dir: Path) -> None:
        self.path = Path(data_dir) / RENAME_LOG_FILENAME
        self._lock = threading.Lock()

    def append(self, run_id: str, dry_run_job_id: str, steps: list[dict], kind: Optional[str] = None) -> Optional[str]:
        """One line per step (``kind`` overrides the steps' own). Never raises: returns the warning
        for a failed write (printed by the caller, once per run), else None."""
        if not steps:
            return None
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        text = "".join(
            json.dumps(
                {
                    "time": now,
                    "runId": str(run_id or ""),
                    "dryRunJobId": str(dry_run_job_id or ""),
                    "kind": kind or step.get("kind"),
                    "from": step.get("from"),
                    "to": step.get("to"),
                },
                ensure_ascii=False,
            )
            + "\n"
            for step in steps
        )
        try:
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as handle:
                    handle.write(text)
                    handle.flush()
        except Exception as exc:  # noqa: BLE001 - the files are moved; the log is a record only
            return f"Civitai updater: could not write the rename log {self.path} ({exc})."
        return None


class DryRunStore(_JsonStore):
    """The last completed dry run, so its list survives a ComfyUI restart.

    Kept current as decisions change its rows, and marked applied once an apply
    or a recovery moves files (it then stays read-only). Written compact: it
    holds every row of the library.

    ``_lock`` guards the state in memory and is held only briefly, so the event
    loop's reads (``job_id``, ``next_revision``) never wait on the disk.
    ``_write_lock`` serialises the writes; each writes the state as it is when
    its turn comes, so overlapping writes still leave the latest state on disk.
    Row lists handed to the store are owned by it and replaced, never mutated.
    """

    def _write(self, payload: dict, *, durable: bool = False) -> None:
        if self._writable:
            write_json(self.path, payload, compact=True, durable=durable)

    def __init__(self, data_dir: Path) -> None:
        super().__init__(data_dir / LAST_DRY_RUN_FILENAME, "the last dry run")
        self._write_lock = threading.Lock()
        payload = _as_dict(self._read())
        self._data: Optional[dict] = None
        job_id = payload.get("jobId")
        rows = payload.get("rows")
        if isinstance(job_id, str) and job_id and isinstance(rows, list):
            self._data = {
                "jobId": job_id,
                "startedAt": str(payload.get("startedAt") or ""),
                "finishedAt": str(payload.get("finishedAt") or ""),
                "summary": _as_dict(payload.get("summary")),
                "rows": [row for row in rows if isinstance(row, dict)],
                "applied": payload.get("applied") is True,
            }
        # Revisions order row writes that reach the thread pool out of order.
        self._issued = 0
        self._written = 0

    def _flush(self, *, durable: bool = False) -> None:
        with self._write_lock:
            with self._lock:
                if self._data is None:
                    return
                payload = dict(self._data)
            self._write(payload, durable=durable)

    def load(self) -> Optional[dict]:
        with self._lock:
            return json.loads(json.dumps(self._data)) if self._data is not None else None

    def job_id(self) -> Optional[str]:
        with self._lock:
            return self._data["jobId"] if self._data is not None else None

    def next_revision(self) -> int:
        with self._lock:
            self._issued += 1
            return self._issued

    def save(self, snapshot: dict) -> None:
        """Replace the saved dry run with this finished job (a ``JobRecord.as_dict()`` snapshot)."""
        with self._lock:
            self._issued += 1
            self._written = self._issued
            self._data = {
                "jobId": str(snapshot.get("jobId") or ""),
                "startedAt": str(snapshot.get("startedAt") or ""),
                "finishedAt": str(snapshot.get("finishedAt") or ""),
                "summary": _as_dict(snapshot.get("summary")),
                "rows": list(snapshot.get("items") or []),
                "applied": False,
            }
        self._flush()

    def update_rows(self, job_id: str, rows: list[dict], revision: int) -> None:
        """Save edited rows of the saved dry run; older revisions and other dry runs are ignored."""
        with self._lock:
            if self._data is None or self._data["jobId"] != job_id or revision <= self._written:
                return
            self._written = revision
            self._data["rows"] = rows
        self._flush()

    def mark_applied(self) -> Optional[str]:
        """Files moved: the saved rows may now name other files, so they stay read-only.

        Synced to disk. Returns None, or a warning when the flag could not be
        saved: the saved run is then deleted, since a missing run is safe and a
        stale one that could be applied again after a restart is not.
        """
        with self._lock:
            if self._data is None or self._data["applied"]:
                return None
            self._data["applied"] = True
        try:
            self._flush(durable=True)
            return None
        except OSError as exc:
            return self._drop_after_failed_write(exc)

    def _drop_after_failed_write(self, exc: OSError) -> str:
        with self._write_lock:
            with self._lock:
                self._data = None
            try:
                self.path.unlink(missing_ok=True)
                warning = (
                    f"Could not save that this dry run was applied ({exc}), so its saved copy was deleted: "
                    "after a restart it is gone instead of coming back as if it had not been applied."
                )
            except OSError as unlink_exc:
                warning = (
                    f"Could not save that this dry run was applied ({exc}) and could not delete {self.path} "
                    f"({unlink_exc}). Delete that file by hand before restarting ComfyUI, or the dry run comes "
                    "back after the restart as if it had not been applied."
                )
        print(f"Civitai updater: {warning}")
        return warning
