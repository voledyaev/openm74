"""Offline handover checks with the same persisted evidence as a standard job."""

import copy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from openm74 import job_record as records, job_report as report, read_record
from openm74.i18n import t
from openm74.outcome import JobEvidence, headline


class JobReportTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.image = bytes([21]) * records.IMAGE_BYTES
        self.source = self.folder / "private-image-419.bin"
        self.source.write_bytes(self.image)
        self.identity = dict(
            manuf=17,
            chipid=34,
            revision=3,
            mem_type=5,
            modules=[1, 2],
            flash_bytes=records.IMAGE_BYTES,
            serial="PRIVATE-UNIT-446",
            adapter="PRIVATE-MODULE-773",
        )
        self.original = self.folder / "private-backup-624.bin"
        self.original.write_bytes(bytes(records.IMAGE_BYTES))

    def attempt(self, mode, *, prior=None, backup=None, failure=False):
        writer = records.RecordWriter.start(self.folder, self.source, self.image, mode, prior)
        try:
            writer.target(self.identity)
            job = JobEvidence("write", mode, tracks_erase=True)
            if backup:
                writer.backup(backup, backup.read_bytes(), self.image)
                job.observe(
                    "stage",
                    dict(
                        stage="backup-saved",
                        path=str(backup),
                        sha256=records.digest(backup.read_bytes()),
                        bytes=records.IMAGE_BYTES,
                    ),
                )
            if failure and backup:
                writer.before_erase(0xC02000)
                job.erase_requested = True
                job.observe(
                    "result",
                    dict(what="write", ok=False, interrupted=True, detail="PRIVATE-ERROR-CONTENTS"),
                )
            elif failure:
                job.observe(
                    "result",
                    dict(
                        what="backup",
                        ok=False,
                        wrote_nothing=True,
                        reason="backup_failed",
                        detail="PRIVATE-ERROR-CONTENTS",
                    ),
                )
            else:
                job.observe("stage", dict(stage="writing", addr=0xC02000, bytes=8192))
                writer.sector(0xC02000, "programmed")
                job.observe("result", dict(what="write", ok=True, written=1))
                if mode == "reliable":
                    job.observe("result", dict(what="verify", ok=True))
            out = job.finish(int(failure))
            writer.finish(out)
            return writer.path, out
        finally:
            writer.close()

    def test_session_error_prevents_success_label_even_when_all_bytes_were_saved(self):
        path = read_record.save(
            self.folder, str(self.source),
            dict(bytes=len(self.image), sha256=records.digest(self.image),
                 reference_status="not_requested"),
            dict(status="read_incomplete", exit_code=1), None, None)
        record = read_record.load_record(path)
        for local in (True, False):
            text = report.render(record, local=local)
            self.assertIn(t("job.read_incomplete"), text)
            self.assertNotIn(t("record.full"), text)
            self.assertIn(records.digest(self.image), text)

    def test_matching_prefix_still_reports_missing_bytes_and_omits_private_paths(self):
        data = b"private-prefix"
        reference = data + b"-private-tail"
        path = read_record.save(
            self.folder, str(self.source),
            dict(bytes=len(data), sha256=records.digest(data), reference_status="match"),
            dict(status="partial_capture", exit_code=1), len(data) + 1,
            dict(path=str(self.original), bytes=len(reference), sha256=records.digest(reference),
                 compared_bytes=len(data), compared_sha256=records.digest(data)))
        record = read_record.load_record(path)
        report.export(record, self.folder / "trial.txt")
        text = (self.folder / "trial.txt").read_text(encoding="utf-8")
        self.assertIn(t("record.short_by", 1), text)
        self.assertIn(t("record.not_full"), text)
        self.assertIn(t("record.prefix", len(data)), text)
        self.assertIn(records.digest(reference), text)
        self.assertIn(records.digest(data), text)
        for private in (str(self.folder), self.source.name, self.original.name, "private-prefix"):
            self.assertNotIn(private, text)
        local = report.render(record, local=True)
        self.assertIn(str(self.original), local)
        self.assertIn(t("record.whole_compare"), local)
        record["reference"]["compared_sha256"] = records.digest(reference)
        with self.assertRaises(records.RecordError):
            report.render(record)

    def test_retry_original_and_later_snapshot_are_distinct(self):
        path, failed = self.attempt("fast", backup=self.original, failure=True)
        later = self.folder / "private-later-865.bin"
        data = bytearray(self.original.read_bytes())
        data[-1] = 42
        later.write_bytes(data)
        path, complete = self.attempt("reliable", prior=path, backup=later)
        record = records.load_record(path)
        share = self.folder / "share.txt"
        report.export(record, share)
        text = share.read_text(encoding="utf-8")
        self.assertIn(headline(failed), text)
        self.assertIn(headline(complete), text)
        self.assertLess(text.index(t("record.attempt", 1)), text.index(t("record.attempt", 2)))
        self.assertIn(
            records.digest(self.original.read_bytes()), text.split(t("record.attempt", 1))[0]
        )
        self.assertIn(records.digest(data), text.split(t("record.later"))[1])
        for secret in (
            str(self.folder),
            self.source.name,
            self.original.name,
            later.name,
            "PRIVATE-MODULE-773",
            "PRIVATE-UNIT-446",
            "PRIVATE-ERROR-CONTENTS",
        ):
            self.assertNotIn(secret, text)
        local = report.render(record, local=True)
        for p in (self.source, self.original, later):
            self.assertIn(str(p), local)

    def test_running_record_keeps_unknown_outcome(self):
        writer = records.RecordWriter.start(self.folder, self.source, self.image, "fast")
        try:
            text = report.render(records.load_record(writer.path))
        finally:
            writer.close()
        self.assertIn(t("record.running"), text)
        self.assertIn(t("record.unknown"), text.split(t("record.attempt", 1))[1])

    def test_failed_job_has_no_invented_backup(self):
        path, out = self.attempt("fast", failure=True)
        text = report.render(records.load_record(path))
        self.assertIn(t("record.failed"), text)
        self.assertIn(headline(out), text)
        self.assertIn(t("record.original") + "\n" + t("record.unknown"), text)

    def test_damaged_record_cannot_be_exported_as_success(self):
        path, _ = self.attempt("fast", backup=self.original)
        original = records.load_record(path)
        for field in ("hash", "mode", "verification", "outcome_missing"):
            with self.subTest(field=field):
                record = copy.deepcopy(original)
                attempt = record["attempts"][0]
                if field == "hash":
                    record["image"]["sha256"] = "PRIVATE-RAW"
                elif field == "mode":
                    attempt["mode"] = "PRIVATE-MODE"
                elif field == "verification":
                    attempt["outcome"]["verification"] = "final_byte_readback"
                else:
                    attempt["outcome"] = None
                output = self.folder / (field + ".txt")
                with self.assertRaises(records.RecordError) as error:
                    report.export(record, output)
                self.assertEqual(error.exception.code, "record_invalid")
                self.assertFalse(output.exists())

    def test_export_preserves_existing_file_and_link(self):
        path, _ = self.attempt("fast", backup=self.original)
        record = records.load_record(path)
        self.assertIn(headline(record["attempts"][0]["outcome"]), report.render(record))
        existing = self.folder / "report.txt"
        existing.write_bytes(b"preserve me")
        with self.assertRaises(ValueError):
            report.export(record, existing)
        self.assertEqual(existing.read_bytes(), b"preserve me")
        link = self.folder / "linked.txt"
        try:
            link.symlink_to(existing)
        except OSError:
            self.skipTest("symlinks unavailable")
        with self.assertRaises(ValueError):
            report.export(record, link)
        self.assertTrue(link.is_symlink())
        self.assertEqual(existing.read_bytes(), b"preserve me")


if __name__ == "__main__":
    unittest.main()
