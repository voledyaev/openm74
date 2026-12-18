"""Local continuity evidence for a backed-up full-image write."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import uuid

from . import __version__

IMAGE_BYTES = 832 * 1024
BOOT_BYTES = 0x2000
PREFIX = "openm74-job-"
MAX_RECORD_BYTES = 16 * 1024 * 1024
TRIAL_PREFIX = b"OPENM74 TRAINING ONLY - NO ECU\n"


def is_trial_image(data):
    return data.startswith(TRIAL_PREFIX)


class RecordError(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(data):
    return hashlib.sha256(data).hexdigest().upper()


def read_regular(path, limit):
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError("expected a regular file within the allowed size")
        data = stream.read(limit + 1)
        if len(data) != info.st_size:
            raise ValueError("file changed while being read")
        return data


def require(ok):
    if not ok:
        raise ValueError("invalid full-image job record")


def is_number(value):
    return type(value) is int and value >= 0


def is_sha(value):
    return isinstance(value, str) and len(value) == 64 and all(
        char in "0123456789ABCDEF" for char in value)


def timestamp(value):
    require(isinstance(value, str) and datetime.fromisoformat(value).tzinfo is not None)


def absolute_file(path):
    return isinstance(path, str) and "\x00" not in path and os.path.isabs(path)


def file_info(value):
    require(isinstance(value, dict) and absolute_file(value.get("path"))
            and value.get("bytes") == IMAGE_BYTES and is_sha(value.get("sha256")))


def target_info(value):
    if value is not None:
        require(isinstance(value, dict) and all(is_number(value.get(k)) for k in
                ("manuf", "chipid", "revision", "mem_type", "flash_bytes"))
                and isinstance(value.get("modules"), list) and value["modules"]
                and all(is_number(addr) for addr in value["modules"]))


def status_for(outcome):
    if outcome is None:
        return "running"
    if outcome["ok"]:
        return "complete"
    if outcome["status"] == "write_incomplete" or (outcome.get("failure") or {}).get("interrupted"):
        return "interrupted"
    return "failed"


def check_structure(path, record):
    require(isinstance(record, dict) and type(record.get("schema")) is int
            and record["schema"] == 1 and record.get("operation") == "flash"
            and isinstance(record.get("id"), str)
            and Path(path).name == PREFIX + str(uuid.UUID(record["id"])) + ".json"
            and isinstance(record.get("version"), str))
    require("trial" not in record or record["trial"] is True)
    timestamp(record["created"])
    timestamp(record["updated"])
    file_info(record["image"])
    target_info(record["identity"])
    require(record["boot_sha256"] is None or is_sha(record["boot_sha256"]))
    if record["original_backup"] is not None:
        file_info(record["original_backup"])
        require(is_sha(record["boot_sha256"]))
    attempts = record["attempts"]
    require(isinstance(attempts, list) and attempts)
    for index, attempt in enumerate(attempts):
        require(isinstance(attempt, dict) and attempt.get("mode") in ("fast", "reliable")
                and isinstance(attempt.get("phase"), str) and attempt["phase"])
        timestamp(attempt["started"])
        require(isinstance(attempt["stages"], list) and attempt["stages"]
                and all(isinstance(stage, str) for stage in attempt["stages"]))
        require(attempt["intended"] == dict(addr=0xC02000, bytes=IMAGE_BYTES - BOOT_BYTES))
        require(isinstance(attempt["excluded"], list) and all(
            isinstance(item, dict) and is_number(item.get("addr"))
            and is_number(item.get("image_bytes")) for item in attempt["excluded"]))
        require(isinstance(attempt["sectors"], list) and all(
            isinstance(item, list) and len(item) == 2 and is_number(item[0])
            and item[1] in ("programmed", "matched", "unmapped") for item in attempt["sectors"]))
        require(attempt["last_checked_sector"] is None or is_number(attempt["last_checked_sector"]))
        target_info(attempt.get("identity"))
        if attempt["backup"] is not None:
            file_info(attempt["backup"])
            require(is_sha(attempt.get("boot_sha256")))
        outcome = attempt["outcome"]
        if outcome is not None:
            timestamp(attempt["finished"])
            require(isinstance(outcome, dict) and outcome.get("operation") == "write"
                    and outcome.get("mode") == attempt["mode"] and type(outcome.get("ok")) is bool
                    and is_number(outcome.get("exit_code"))
                    and outcome.get("status") in ("write_complete", "write_incomplete",
                                                  "write_refused")
                    and outcome["ok"] == (outcome["exit_code"] == 0)
                    and outcome["ok"] == (outcome["status"] == "write_complete")
                    and (outcome.get("failure") is None or isinstance(outcome["failure"], dict)))
            require(isinstance(outcome["scope"], dict) and all(is_number(v)
                    for v in outcome["scope"].values()))
            if outcome.get("backup") is not None:
                file_info(outcome["backup"])
            if "record_path" in outcome:
                require(absolute_file(outcome["record_path"]))
            require(outcome["verification"] in (None, "sector_checksum", "final_byte_readback")
                    and all(is_number(outcome.get(k)) for k in
                            ("written", "skipped", "unmapped_regions", "unplaced_bytes"))
                    and isinstance(outcome["unmapped_addresses"], list)
                    and all(is_number(addr) for addr in outcome["unmapped_addresses"]))
            require(not outcome["ok"] or index == len(attempts) - 1)
        if index == len(attempts) - 1:
            require(record["status"] == status_for(outcome))
    if record["original_backup"] is not None:
        require(attempts[0]["backup"] == record["original_backup"]
                and attempts[0]["boot_sha256"] == record["boot_sha256"]
                and attempts[0]["identity"] == record["identity"])


def _load(path, reviewed=None):
    try:
        entry = os.lstat(path)
        if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
            raise RecordError("record_invalid", "Choose the original regular job file.")
        raw = read_regular(path, MAX_RECORD_BYTES)
        if reviewed and reviewed != (str(Path(path).absolute()), digest(raw).lower()):
            raise RecordError("record_changed", "Record changed since confirmation.")
        data = json.loads(raw)
        check_structure(path, data)
        return data
    except RecordError:
        raise
    except OSError as exc:
        raise RecordError("record_unreadable", str(exc)) from exc
    except (KeyError, ValueError, TypeError, AttributeError, RecursionError) as exc:
        raise RecordError("record_invalid", str(exc)) from exc


def load_record(path):
    return _load(path)


def list_records(directory):
    rows = []
    try:
        paths = [p for p in Path(directory).absolute().iterdir()
                 if p.name.startswith(PREFIX) and p.suffix == ".json"]
    except OSError as exc:
        raise RecordError("record_unreadable", str(exc)) from exc
    for path in paths:
        try:
            item = load_record(path)
        except RecordError as exc:
            item = dict(status="unreadable", error=str(exc), error_code=exc.code)
        rows.append((str(path), item))
    return sorted(rows, key=lambda row: str(row[1].get("updated", "")), reverse=True)


def validate(record, image):
    if record["status"] == "complete":
        raise RecordError("record_complete", "This job already completed.")
    if len(image) != IMAGE_BYTES or digest(image) != record["image"]["sha256"]:
        raise RecordError("image_changed", "The input image differs from the recorded image.")
    identity = record.get("identity")
    if (not isinstance(identity, dict) or not isinstance(identity.get("modules"), list)
            or not identity["modules"] or not record.get("boot_sha256")):
        raise RecordError("evidence_missing", "Original target evidence is incomplete.")
    _verify_original(record)
    if record.get("trial"):
        raise RecordError("trial_only", "This synthetic trial is for offline review only.")


def _verify_original(record):
    original = record.get("original_backup")
    if not isinstance(original, dict) or not isinstance(original.get("path"), str):
        raise RecordError("backup_unavailable", "No verified original backup is recorded.")
    try:
        data = read_regular(original["path"], IMAGE_BYTES)
    except (OSError, ValueError) as exc:
        raise RecordError("backup_unavailable", str(exc)) from exc
    if (len(data) != IMAGE_BYTES or original.get("bytes") != IMAGE_BYTES
            or digest(data) != original.get("sha256")
            or digest(data[:BOOT_BYTES]) != record["boot_sha256"]):
        raise RecordError("backup_changed", "The original backup differs from the recorded copy.")


def check_continuation(path, image_bytes):
    record = load_record(path)
    validate(record, image_bytes)
    return record


@contextmanager
def record_lock(path):
    # A stable sibling is needed: atomic replacement changes the record's inode.
    # Kernel locks release after a crash. Removing the lock file would allow two
    # processes to lock different inodes for the same job.
    try:
        stream = open(str(path) + ".lock", "a+b")
    except OSError as exc:
        raise RecordError("record_io", str(exc)) from exc
    with stream:
        try:
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RecordError("record_busy", "The job record is in use.") from exc
        yield


class RecordWriter:
    def __init__(self, path, image_path, image, mode, continued, reviewed=None):
        self.path = str(Path(path).absolute())
        self.image_path = str(Path(image_path).absolute())
        self.first_erase = True
        self.lock = record_lock(self.path)
        self.lock.__enter__()
        try:
            if continued:
                self.data = _load(self.path, reviewed)
                validate(self.data, image)
            else:
                self.data = dict(schema=1, id=Path(path).stem[len(PREFIX):], operation="flash",
                                 created=now(), version=__version__, attempts=[],
                                 image=dict(path=os.path.abspath(image_path), bytes=len(image),
                                            sha256=digest(image)), identity=None,
                                 boot_sha256=None, original_backup=None)
            self.continued = continued
            self.attempt = dict(started=now(), mode=mode, phase="reviewed", stages=["reviewed"],
                                backup=None, outcome=None, last_checked_sector=None,
                                sectors=[], excluded=[],
                                intended=dict(addr=0xC02000, bytes=IMAGE_BYTES - BOOT_BYTES))
            self.data["status"] = "running"
            self.data["attempts"].append(self.attempt)
            self.flush()
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.lock is not None:
            self.lock.__exit__(None, None, None)
            self.lock = None

    @classmethod
    def start(cls, directory, image_path, image, mode, continuation=None, reviewed=None):
        path = continuation or Path(directory) / (PREFIX + str(uuid.uuid4()) + ".json")
        return cls(path, image_path, image, mode, bool(continuation), reviewed)

    def flush(self):
        self.data["updated"] = now()
        temp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=False,
                                             dir=Path(self.path).parent,
                                             prefix=".openm74-job-") as stream:
                temp = stream.name
                json.dump(self.data, stream, ensure_ascii=True, separators=(",", ":"))
                if stream.tell() > MAX_RECORD_BYTES:
                    raise RecordError("record_io", "The job would exceed the record size limit.")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, self.path)
            temp = None
            if os.name != "nt":
                directory = os.open(Path(self.path).parent, os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
        except OSError as exc:
            raise RecordError("record_io", str(exc)) from exc
        finally:
            if temp and os.path.exists(temp):
                os.unlink(temp)

    def phase(self, phase):
        if self.attempt["phase"] != phase:
            self.attempt["phase"] = phase
            self.attempt["stages"].append(phase)
            self.flush()

    def target(self, identity):
        self.attempt["identity"] = identity
        if self.continued and (not identity or identity != self.data["identity"]):
            raise RecordError("target_changed", "Target identification or flash layout changed.")
        if not self.continued:
            self.data["identity"] = identity
        self.flush()

    def backup(self, path, whole, image):
        boot = digest(whole[:BOOT_BYTES])
        copy = dict(path=os.path.abspath(path), bytes=len(whole), sha256=digest(whole))
        self.attempt["backup"] = copy
        self.attempt["boot_sha256"] = boot
        self.flush()
        if self.continued:
            validate(self.data, image)
            if boot != self.data["boot_sha256"]:
                raise RecordError("target_changed", "Preserved boot sector changed.")
        else:
            self.data["boot_sha256"] = boot
            self.data["original_backup"] = copy
        self.phase("backup-verified")

    def before_erase(self, addr):
        if self.first_erase:
            if self.continued:
                try:
                    image = read_regular(self.image_path, IMAGE_BYTES)
                except (OSError, ValueError) as exc:
                    raise RecordError("image_changed", str(exc)) from exc
                validate(self.data, image)
            else:
                # The ECU checksum verified the capture in memory. The saved
                # recovery file must still match it at the first erase.
                _verify_original(self.data)
            self.first_erase = False
        self.attempt["erase_requested_at"] = addr
        self.attempt["phase"] = "erase-requested"
        self.flush()

    def sector(self, addr, disposition):
        self.attempt["phase"] = "sector-checked" if disposition != "unmapped" else "unmapped"
        if disposition != "unmapped":
            self.attempt["last_checked_sector"] = addr
        self.attempt["sectors"].append([addr, disposition])
        self.flush()

    def finish(self, outcome):
        self.attempt["finished"] = now()
        saved = outcome.copy()
        if outcome.get("backup"):
            path = os.path.abspath(outcome["backup"]["path"])
            saved["backup"] = dict(outcome["backup"], path=path)
        self.attempt["outcome"] = saved
        self.data["status"] = status_for(outcome)
        self.flush()
