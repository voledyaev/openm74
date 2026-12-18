"""Bounded evidence for a standard read or write, independent of the log and transport."""
from .i18n import t


class JobEvidence:
    def __init__(self, operation, mode="reliable", *, tracks_erase=False):
        self.tracks_erase = tracks_erase
        self.operation = operation
        self.mode = mode
        self.read = self.write = self.verify = self.failed = None
        self.scope = {}
        self.backup = None
        self.unmapped = {}
        self.boot_differences = 0
        self.erase_requested = False
        self.phase = None
        self.last_checked_sector = None
        self.matching_sectors = 0
        self.programmed_sectors = 0

    def observe(self, kind, ev):
        if kind == "result":
            what = ev.get("what")
            if what == "write":
                self.verify = None
            if what in ("read", "write", "verify"):
                setattr(self, what, ev.copy())
            if self.failed is None and ev.get("ok") is not True:
                self.failed = ev.copy()
        elif kind == "progress" and ev.get("op") == "write" and ev.get("unit") == "sectors":
            addr = ev.get("addr")
            if addr is not None and addr not in self.unmapped:
                self.last_checked_sector = addr
                if ev.get("skipped"):
                    self.matching_sectors += 1
                else:
                    self.programmed_sectors += 1
        elif kind == "stage":
            self.phase = ev.get("stage")
            if self.phase == "writing":
                self.scope = {k: ev[k] for k in ("addr", "bytes") if k in ev}
            elif self.phase == "backup-saved":
                self.backup = {k: ev[k] for k in ("path", "sha256", "bytes") if k in ev}
        elif kind == "problem":
            if ev.get("kind") == "unmapped":
                self.unmapped[ev["addr"]] = ev.get("image_bytes", 0)
            elif ev.get("kind") == "boot_sector_differs":
                self.boot_differences = ev.get("differing", 0)

    def finish(self, code):
        read, write, verify = self.read or {}, self.write or {}, self.verify or {}
        method = None
        if self.operation == "read":
            if read.get("short_by") and read.get("sha256") and read.get("path"):
                status = "partial_capture"
            elif code or self.failed or read.get("ok") is not True:
                status = "read_incomplete"
            else:
                status = "read_complete"
        else:
            complete = write.get("ok") is True and (
                self.mode == "fast" or verify.get("ok") is True)
            if not code and not self.failed and complete:
                status = "write_complete"
                method = "sector_checksum" if self.mode == "fast" else "final_byte_readback"
            elif self.erase_requested or write.get("written") or write.get("ok") is True:
                status = "write_incomplete"
            elif (self.failed and self.failed.get("wrote_nothing")) or (
                    self.tracks_erase and (self.failed or code)):
                status = "write_refused"
            else:
                status = "write_incomplete"
        regions = max(len(self.unmapped), write.get("unmapped", 0), verify.get("unmapped", 0))
        unplaced = max(sum(self.unmapped.values()), write.get("unmapped_image_bytes", 0),
                       verify.get("unmapped_image_bytes", 0))
        ok = status in ("read_complete", "write_complete")
        saved = read.get("ok") is True or status == "partial_capture"
        return dict(operation=self.operation, mode=self.mode, status=status, ok=ok,
                    exit_code=code or int(not ok), verification=method,
                    reference_status=read.get("reference_status"), bytes=read.get("bytes"),
                    short_by=read.get("short_by"), path=read.get("path") if saved else None,
                    sha256=read.get("sha256"),
                    scope=self.scope, backup=self.backup,
                    last_checked_sector=self.last_checked_sector,
                    erase_requested=self.erase_requested,
                    written=write.get("written", self.programmed_sectors),
                    skipped=write.get("skipped", self.matching_sectors),
                    unmapped_regions=regions, unplaced_bytes=unplaced,
                    unmapped_addresses=sorted(self.unmapped),
                    boot_differences=self.boot_differences,
                    phase=self.phase, failure=self.failed)


def headline(outcome, lang=None):
    def tr(key, *args):
        return t(key, *args, lang=lang)

    status = outcome["status"]
    if status == "partial_capture":
        return tr("job.partial", outcome["bytes"], outcome["short_by"])
    if status == "read_complete":
        key = {"match": "job.read_match", "different": "job.read_different",
               "unavailable": "job.read_unchecked", "out_of_range": "job.read_unchecked",
               "not_requested": "job.read_no_reference"}
        return tr(key.get(outcome["reference_status"], "job.read"), outcome["bytes"] or 0)
    text = tr("job." + (outcome["verification"] or status))
    if status == "write_complete":
        text += " " + tr("job.sectors", outcome["written"], outcome["skipped"])
    if status == "write_refused" and outcome["failure"] and (
            outcome["failure"].get("what") == "backup"
            or outcome["failure"].get("reason") == "backup_failed"):
        text += " " + tr("job.backup_failed")
    if outcome["unmapped_regions"]:
        text += " " + tr("job.unmapped", outcome["unmapped_regions"], outcome["unplaced_bytes"])
        if outcome["unmapped_addresses"]:
            text += " (0x%06X)" % outcome["unmapped_addresses"][0]
    if outcome["boot_differences"]:
        text += " " + tr("job.boot", outcome["boot_differences"])
    return text
