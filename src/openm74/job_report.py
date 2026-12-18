"""Render an operation record locally, or share just the evidence on an allow-list."""

from datetime import datetime
import os
from pathlib import Path
import re

from . import job_record, read_record
from .i18n import STRINGS, t
from .outcome import headline


def reason(code):
    key = "record." + str(code)
    return t(key if key in STRINGS else "record.record_invalid")


def timestamp(value):
    try:
        return datetime.fromisoformat(value).isoformat(sep=" ", timespec="seconds")
    except (TypeError, ValueError):
        return "—"


def _hash(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-fA-F]{64}", value):
        raise ValueError(t("record.record_invalid"))
    return value.upper()


def _file(title, item, local):
    yield t("record." + title)
    if not item:
        yield t("record.unknown")
        return
    if local:
        yield item["path"]
    yield t("record.bytes", item["bytes"]) + " · SHA-256 " + _hash(item["sha256"])


def read_status(record):
    if record["outcome_status"] == "read_incomplete":
        return t("job.read_incomplete")
    return t("record." + record["status"])


def _read_lines(record, local):
    read_record.validate(record)
    version = record["version"]
    yield t("record.read_title") + (
        " " + version if re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}", version) else ""
    )
    yield timestamp(record["created"]) + " · " + read_status(record)
    yield t("record.read_size", record["requested_bytes"], record["flash_bytes"], record["bytes"])
    if record["short_by"]:
        yield t("record.short_by", record["short_by"])
    if record["bytes"] < record["flash_bytes"]:
        yield t("record.not_full")
    yield ""
    yield from _file("capture", record, local)
    yield ""
    yield t("record.ref_" + record["reference_status"])
    ref = record["reference"]
    if ref:
        yield from _file("reference", ref, local)
        count = ref["compared_bytes"]
        if count and count < ref["bytes"]:
            yield t("record.prefix", count) + " · " + _hash(ref["compared_sha256"])
            if local:
                yield t("record.whole_compare")
    yield t("record.read_limit")


def _lines(record, local):
    if record["status"] not in ("running", "failed", "interrupted", "complete"):
        raise ValueError(t("record.record_invalid"))
    last = record["attempts"][-1].get("outcome") or {}
    if (record["status"] == "complete") != (last.get("status") == "write_complete"):
        raise ValueError(t("record.record_invalid"))
    if record.get("trial"):
        yield t("record.trial")
    version = record.get("version", "")
    yield t("record.report") + (
        " " + version if re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}", version) else ""
    )
    yield timestamp(record["updated"]) + " · " + t("record." + record["status"])
    yield t("record.limit")
    if len(record["attempts"]) > 1:
        prior = record["attempts"][:-1]
        uncertain = any(a.get("erase_requested_at") is not None or
                        (a.get("outcome") or {}).get("status") == "write_incomplete"
                        for a in prior)
        if uncertain and last.get("status") == "write_refused":
            yield t("record.previous")
        else:
            yield t("record.retries")
    yield ""
    yield from _file("image", record["image"], local)
    yield ""
    yield from _file("original", record.get("original_backup"), local)
    identity = record.get("identity")
    if identity:
        yield ""
        yield (
            t("record.identity")
            + " · "
            + " · ".join(
                "%s 0x%X" % (key, identity[key])
                for key in ("manuf", "chipid", "revision", "mem_type")
                if type(identity.get(key)) is int
            )
        )
    if record.get("boot_sha256"):
        yield t("record.boot") + " · SHA-256 " + _hash(record["boot_sha256"])
    for n, attempt in enumerate(record["attempts"], 1):
        mode = {"fast": "ui.fast_short", "reliable": "ui.reliable_short"}[attempt["mode"]]
        yield ""
        yield " · ".join((t("record.attempt", n), timestamp(attempt["started"]), t(mode)))
        if n > 1 and attempt.get("backup"):
            yield from _file("later", attempt["backup"], local)
            boot = attempt.get("boot_sha256")
            if boot and record.get("boot_sha256") and boot != record["boot_sha256"]:
                yield t("record.boot_changed")
                yield t("record.boot") + " · SHA-256 " + _hash(boot)
        phase = attempt.get("phase")
        if phase in ("identity", "handshake", "handoff", "calibrated", "protection"):
            phase = "connect"
        if phase in (
            "reviewed",
            "connect",
            "backup",
            "backup-saved",
            "backup-verified",
            "erase-requested",
            "sector-checked",
            "unmapped",
            "writing",
            "verifying",
        ):
            yield t("record.stage") + " · " + t("record." + phase)
        if attempt.get("last_checked_sector") is not None:
            yield t("record.last") + " · 0x%06X" % attempt["last_checked_sector"]
        out = attempt.get("outcome")
        scope = (out or {}).get("scope") or attempt["intended"]
        yield (t("record.planned") + " · 0x%06X · " % scope["addr"]
               + t("record.bytes", scope["bytes"]))
        if not out or not out["ok"]:
            states = [state for _, state in attempt["sectors"] if state != "unmapped"]
            if states:
                yield t("record.progress", len(states), states.count("matched"))
        if attempt["excluded"]:
            yield t("record.excluded") + " · " + ", ".join(
                "0x%06X" % addr for addr in sorted({row["addr"] for row in attempt["excluded"]})
            )
        if not out:
            yield t("record.unknown")
            continue
        if out["status"] not in ("write_incomplete", "write_complete", "write_refused"):
            raise ValueError(t("record.record_invalid"))
        if out["ok"] is not (out["status"] == "write_complete"):
            raise ValueError(t("record.record_invalid"))
        if out["status"] == "write_complete":
            if (
                out["verification"]
                != {"fast": "sector_checksum", "reliable": "final_byte_readback"}[attempt["mode"]]
            ):
                raise ValueError(t("record.record_invalid"))
        elif out.get("verification") is not None:
            raise ValueError(t("record.record_invalid"))
        yield headline(out)
        if out.get("unmapped_addresses") and not attempt["excluded"]:
            yield ", ".join("0x%06X" % addr for addr in out["unmapped_addresses"])
        code = (out.get("failure") or {}).get("reason")
        if code and "record." + code in STRINGS:
            yield reason(code)


def render(record, *, local=False):
    try:
        lines = _read_lines if record.get("operation") == "oneshot" else _lines
        return "\n".join(lines(record, local)) + "\n"
    except (IndexError, KeyError, TypeError, AttributeError, ValueError, OverflowError) as exc:
        raise job_record.RecordError("record_invalid", t("record.record_invalid")) from exc


def export(record, filename):
    # Create a fresh file so a mistaken selection cannot replace a backup,
    # a different job's input, or a previous handover.
    target = Path(filename)
    if target.suffix.lower() != ".txt":
        raise ValueError(t("record.new_file"))
    text = render(record)
    try:
        stream = target.open("x", encoding="utf-8")
    except FileExistsError as exc:
        raise ValueError(t("record.new_file")) from exc
    try:
        with stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        target.unlink(missing_ok=True)
        raise
