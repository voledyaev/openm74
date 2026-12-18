"""Offline evidence of a saved one-shot capture, independent of write continuity."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat
import uuid

from . import __version__
from .job_record import IMAGE_BYTES, RecordError, absolute_file, is_number, is_sha, now, timestamp

PREFIX = "openm74-read-"


@contextmanager
def _regular(path, publishing_alias=None):
    def safe_links(info):
        if info.st_nlink == 1:
            return True
        if publishing_alias is None or info.st_nlink != 2:
            return False
        try:
            return os.path.samestat(info, os.lstat(publishing_alias))
        except FileNotFoundError:
            return False

    initial = os.lstat(path)
    if not stat.S_ISREG(initial.st_mode) or not safe_links(initial):
        raise ValueError("expected a regular file with no links")
    flags = os.O_RDONLY
    for name in ("O_NOFOLLOW", "O_NONBLOCK", "O_BINARY"):
        flags |= getattr(os, name, 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(initial, opened):
            raise ValueError("file was replaced while being opened")
        yield stream, opened
        final = os.lstat(path)
        # Compare timestamps from the same API. On Windows, lstat and fstat
        # can disagree about times even for a single unchanged file.
        if (not os.path.samestat(opened, final) or not safe_links(final)
                or final.st_size != opened.st_size or final.st_size != initial.st_size
                or final.st_mtime_ns != initial.st_mtime_ns
                or final.st_ctime_ns != initial.st_ctime_ns):
            raise ValueError("file changed while being read")


def _status(size, requested, limit):
    if size < requested:
        return "partial"
    return "full" if limit is None else "limited"


def _check(row):
    if (type(row["schema"]) is not int or row["schema"] != 1 or row["operation"] != "oneshot"
            or str(uuid.UUID(row["id"])) != row["id"]
            or not isinstance(row["version"], str) or not absolute_file(row["path"])
            or not is_sha(row["sha256"]) or row["flash_bytes"] != IMAGE_BYTES):
        raise ValueError("invalid read record")
    timestamp(row["created"])
    limit = row["limit"]
    requested, size = row["requested_bytes"], row["bytes"]
    if ((limit is not None and (not is_number(limit) or limit > IMAGE_BYTES))
            or not is_number(requested) or requested != (limit or IMAGE_BYTES)
            or not is_number(size) or not 0 < size <= requested or not is_number(row["short_by"])
            or row["short_by"] != requested - size
            or row["status"] != _status(size, requested, limit)
            or not is_number(row["exit_code"])):
        raise ValueError("inconsistent capture length or status")
    if row["status"] == "partial":
        if row["outcome_status"] != "partial_capture" or not row["exit_code"]:
            raise ValueError("invalid partial capture outcome")
    elif (row["outcome_status"], bool(row["exit_code"])) not in (
            ("read_complete", False), ("read_incomplete", True)):
        raise ValueError("invalid completed capture outcome")
    comparison = row["reference_status"]
    ref = row["reference"]
    if comparison not in ("match", "different", "unavailable", "out_of_range", "not_requested"):
        raise ValueError("invalid reference comparison")
    if ref is None:
        if comparison not in ("unavailable", "not_requested"):
            raise ValueError("missing reference evidence")
    elif (comparison == "not_requested" or not absolute_file(ref["path"])
          or not is_number(ref["bytes"]) or not is_sha(ref["sha256"])):
        raise ValueError("invalid reference evidence")

    if row["reference_scope"] != ("prefix" if limit else "whole"):
        raise ValueError("invalid reference comparison scope")
    if comparison in ("match", "different"):
        count, sha = ref["compared_bytes"], ref["compared_sha256"]
        if not is_number(count) or not is_sha(sha) or not ref["bytes"]:
            raise ValueError("missing compared reference extent")
        if limit:
            if count != size or count > ref["bytes"]:
                raise ValueError("invalid compared reference prefix")
        elif count != ref["bytes"]:
            raise ValueError("invalid full reference length")
        if count == ref["bytes"] and sha != ref["sha256"]:
            raise ValueError("contradictory reference digest")
        if (comparison == "match") != (count == size and sha == row["sha256"]):
            raise ValueError("contradictory comparison outcome")
    elif ref and (ref["compared_bytes"] is not None or ref["compared_sha256"] is not None):
        raise ValueError("unexpected compared bytes")
    elif comparison == "out_of_range" and (not limit or ref["bytes"] >= size):
        raise ValueError("reference covers the requested extent")
    elif comparison == "unavailable" and ref and ref["bytes"]:
        raise ValueError("nonempty reference was read")


def validate(row):
    try:
        _check(row)
    except (KeyError, TypeError, AttributeError, ValueError, RecursionError) as exc:
        raise RecordError("record_invalid", str(exc)) from exc


def load_record(path):
    try:
        path = Path(path)
        # A process can stop between publishing the complete inode and unlinking its
        # private staging name. Only this specific sibling can account for a second link.
        staging = path.with_name("." + path.name + ".tmp")
        with _regular(path, staging) as (stream, _):
            data = stream.read(65537)
        if len(data) > 65536:
            raise ValueError("read record exceeds 64 KiB")
        row = json.loads(data)
        validate(row)
        if path.name != PREFIX + row["id"] + ".json":
            raise ValueError("record identifier differs from filename")
        return row
    except OSError as exc:
        raise RecordError("record_unreadable", str(exc)) from exc
    except (KeyError, TypeError, AttributeError, ValueError, RecursionError) as exc:
        raise RecordError("record_invalid", str(exc)) from exc


def list_records(directory):
    try:
        entries = [p for p in Path(directory).absolute().iterdir()
                   if p.name.startswith(PREFIX) and p.suffix == ".json"]
    except OSError as exc:
        raise RecordError("record_unreadable", str(exc)) from exc
    rows = []
    for path in entries:
        try:
            row = load_record(path)
        except RecordError as exc:
            row = dict(status="unreadable", error=str(exc), error_code=exc.code)
        rows.append((str(path), row))
    return sorted(rows, key=lambda item: item[1].get("created", ""), reverse=True)


def _verify(info, path, name):
    if not info:
        raise RecordError(name + "_unavailable", "No file was recorded.")
    target = path if path is not None else info["path"]
    try:
        if path is None and os.path.realpath(target) != target:
            raise ValueError("recorded path now passes through a link")
        with _regular(target) as (stream, st):
            if st.st_size != info["bytes"]:
                raise RecordError(name + "_changed", "File length changed.")
            digest = hashlib.sha256()
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
            if digest.hexdigest().upper() != info["sha256"]:
                raise RecordError(name + "_changed", "File contents changed.")
    except RecordError:
        raise
    except (OSError, ValueError) as exc:
        raise RecordError(name + "_unavailable", str(exc)) from exc


def verify_capture(record, path=None):
    validate(record)
    _verify(record, path, "capture")


def verify_reference(record, path=None):
    validate(record)
    _verify(record["reference"], path, "reference")


def save(directory, capture_path, result, outcome, limit, reference):
    """Publish a complete JSON record without replacing any existing directory entry."""
    ident = str(uuid.uuid4())
    target = Path(directory).absolute() / (PREFIX + ident + ".json")
    size, requested = result["bytes"], limit or IMAGE_BYTES
    row = dict(schema=1, id=ident, version=__version__, operation="oneshot", created=now(),
               status=_status(size, requested, limit), limit=limit, requested_bytes=requested,
               bytes=size, short_by=requested - size, flash_bytes=IMAGE_BYTES,
               path=capture_path, sha256=result["sha256"], reference=reference,
               reference_scope="prefix" if limit else "whole",
               reference_status=result["reference_status"], outcome_status=outcome["status"],
               exit_code=outcome["exit_code"])
    temp = None
    try:
        validate(row)
        staging = target.with_name("." + target.name + ".tmp")
        fd = os.open(staging, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        temp = staging
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(row, stream, ensure_ascii=True)
            stream.flush()
            os.fsync(stream.fileno())
        if os.name == "nt":
            os.rename(temp, target)  # Windows rename refuses an existing destination.
            temp = None
        else:
            os.link(temp, target)
            os.unlink(temp)
            temp = None
            fd = os.open(target.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        return str(target)
    except (OSError, ValueError) as exc:
        raise RecordError("record_io", str(exc)) from exc
    finally:
        if temp is not None:
            try:
                os.unlink(temp)
            except FileNotFoundError:
                pass
