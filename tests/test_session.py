"""Regression checks for offline failures and front-end session isolation."""
import io
import json
import os
from pathlib import Path
import queue
import signal
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import importlib.util

from threading import Event

from openm74 import gui, job_record, klinebsl as K
from openm74.gui import App


class SessionTests(unittest.TestCase):
    def test_reviewed_flash_uses_approved_bytes_only_for_selected_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "flash.bin"
            session = K.Session()
            session.reviewed_flash = (str(path), b"approved")
            path.write_bytes(b"replacement")
            with session.activate():
                self.assertEqual(K.flash_input(str(path)), b"approved")
                with self.assertRaises(ValueError):
                    K.flash_input(str(path) + ".other")
            self.assertEqual(K.flash_input(str(path)), b"replacement")

    def test_storage_probe_checks_space_and_preserves_existing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / ".openm74_write_test"
            marker.write_bytes(b"keep")
            with patch.object(gui.shutil, "disk_usage", return_value=Mock(free=1)):
                free, error = gui.storage_preflight(tmp)
            self.assertEqual(free, 1)
            self.assertIn(tmp, error)
            self.assertEqual(list(Path(tmp).iterdir()), [marker])
            self.assertEqual(marker.read_bytes(), b"keep")

    def test_verify_requires_readable_nonempty_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "image.bin"
            image.write_bytes(b"")
            for reference in (Path(tmp) / "missing.bin", image, Path(tmp)):
                with self.subTest(reference=reference):
                    rc = K.main(["--verify", str(image), "--reference", str(reference)],
                                log=io.StringIO())
                    self.assertEqual(rc, 1)

    def test_verify_exit_and_result_agree_for_input_and_reference_failures(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.dict(os.environ, {"OPENM74_REFERENCE": ""}):
            root = Path(tmp)
            image = root / "input.bin"
            reference = root / "ref.bin"
            for data, ref, ok, status in (
                    (b"abc", None, True, "not_requested"), (b"", None, False, "empty_input"),
                    (b"abc", b"abc", True, "match"), (b"abc", b"abd", False, "different"),
                    (b"ab", b"abc", False, "different"), (b"abc", b"", False, "unavailable")):
                with self.subTest(data=data, ref=ref):
                    image.write_bytes(data)
                    args = ["--progress", "json", "--verify", str(image)]
                    if ref is not None:
                        reference.write_bytes(ref)
                        args.extend(["--reference", str(reference)])
                    events = io.StringIO()
                    rc = K.main(args, events=events, log=io.StringIO())
                    result = json.loads(events.getvalue().splitlines()[-1])
                    self.assertEqual(rc, 0 if ok else 1)
                    self.assertEqual((result["event"], result["what"], result["ok"],
                                      result["reference_status"]), ("result", "verify", ok, status))
            for path in (root, root / "missing"):
                events = io.StringIO()
                self.assertEqual(K.main(["--verify", str(path), "--progress", "json"],
                                        log=io.StringIO(), events=events), 1)
                self.assertEqual(json.loads(events.getvalue())["reason"], "input_error")

    def test_invalid_requests_are_rejected_before_selecting_a_port(self):
        cases = (
            (["--write", "patch.bin", "--addr", "0xC20000", "--len", "-1"], "--len"),
            (["--mon-read", "0", "--len", "0"], "--len"),
            (["--mon-read", "-1"], "--mon-read"),
            (["--linktest", "0"], "--linktest"),
            (["--linktest", "-1"], "--linktest"),
            (["--mon-read", "0xFFFFFF", "--len", "2"], "--mon-read"),
            (["--oneshot", "--limit", "-1"], "--limit"),
            (["--oneshot", "--limit", str(K.FLASH_SIZE + 1)], "--limit"),
            (["--flash", "image.bin", "--addr", "0"], "--addr"),
            (["--flash", "image.bin", "--limit", "4"], "--limit"),
            (["--flash", "image.bin", "--len", "4"], "--len"),
            (["--flash", "image.bin", "--image"], "--image"),
            (["--mon-read", "0", "--write", "patch.bin", "--yes"], "--write"),
            (["--flash", "image.bin", "--verify", "dump.bin"], "--verify"),
        )
        with patch.object(K, "find_port", side_effect=AssertionError("port selected")):
            for argv, option in cases:
                log = io.StringIO()
                with self.subTest(argv=argv):
                    with self.assertRaises(SystemExit) as failure:
                        K.main(argv, log=log)
                    self.assertEqual(failure.exception.code, 2)
                    self.assertIn(option, log.getvalue().split("error:")[-1])

    def test_explicit_read_filename_even_when_it_matches_stitch_default(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(K, "KlineBSL") as transport:
            old_dir = os.getcwd()
            os.chdir(tmp)
            try:
                payload = b"test"
                k = transport.return_value
                k.handshake.return_value = True
                k.start_monitor.return_value = (True, "ready")
                k.mon_read.return_value = payload
                k.retries_used = 0
                preamble = bytes([K.SYNC]) * K.PREAMBLE_LEN
                k.oneshot.return_value = bytes(K.ONESHOT_ECHO) + preamble + payload
                for operation in (["--mon-read", "0xFFFFFC", "--len", "4", "--no-calibrate"],
                                  ["--oneshot", "--limit", "4"]):
                    with self.subTest(operation=operation):
                        output = Path("m74_flash_dump.bin")
                        rc = K.main(["--port", "FAKE", "--out", str(output)] + operation,
                                    log=io.StringIO())
                        self.assertEqual(rc, 0)
                        self.assertEqual(output.read_bytes(), payload)
                        output.unlink()
            finally:
                os.chdir(old_dir)

    def test_recovery_copy_keeps_earlier_files_and_removes_incomplete_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            name = str(Path(tmp) / "backup.bin")
            first = Path(K.save_recovery_copy(name, b"original"))
            second = Path(K.save_recovery_copy(name, b"next session"))
            with patch.object(K.os, "fsync", side_effect=OSError("disk full")), \
                    self.assertRaisesRegex(OSError, "disk full"):
                K.save_recovery_copy(name, b"incomplete")
            self.assertEqual(first.read_bytes(), b"original")
            self.assertEqual(second.read_bytes(), b"next session")
            self.assertEqual(set(Path(tmp).iterdir()), {first, second})

    def write_input(self):
        # The engine now reads the input before attempting to open the transport.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        image = Path(tmp.name) / "input.bin"
        image.write_bytes(bytes(K.SECTOR))
        return str(image)

    def test_failed_open_restores_signal_and_closes_transport(self):
        previous = signal.getsignal(signal.SIGINT)
        try:
            with patch.object(K.KlineBSL, "open", side_effect=OSError("failed")), \
                    patch.object(K.KlineBSL, "close") as close:
                rc = K.main(["--port", "FAKE", "--write", self.write_input(), "--yes"],
                            log=io.StringIO())
            self.assertEqual(rc, 1)
            self.assertIs(signal.getsignal(signal.SIGINT), previous)
            close.assert_called_once()
        finally:
            signal.signal(signal.SIGINT, previous)

    def test_failed_close_still_restores_signal(self):
        previous = signal.getsignal(signal.SIGINT)
        try:
            with patch.object(K.KlineBSL, "open", side_effect=OSError("open failed")), \
                    patch.object(K.KlineBSL, "close", side_effect=OSError("close failed")), \
                    self.assertRaisesRegex(OSError, "close failed"):
                K.main(["--port", "FAKE", "--write", self.write_input(), "--yes"],
                       log=io.StringIO())
            self.assertIs(signal.getsignal(signal.SIGINT), previous)
        finally:
            signal.signal(signal.SIGINT, previous)

    def test_worker_does_not_replace_process_streams_or_arguments(self):
        worker = App.__new__(App)
        worker.q = queue.Queue()
        worker.session = K.Session()
        original = (sys.stdout, sys.stderr, sys.argv)

        def fail_open(transport):
            self.assertIs(sys.stdout, original[0])
            self.assertIs(sys.stderr, original[1])
            self.assertIs(sys.argv, original[2])
            raise OSError("simulated open failure")

        with patch.object(K.KlineBSL, "open", fail_open), \
                patch.object(K.KlineBSL, "close"):
            worker.worker(["openm74", "--port", "FAKE", "--monitor", "--progress", "json"])
        messages = []
        while not worker.q.empty():
            messages.append(worker.q.get_nowait())
        self.assertIn(("done", 1), messages)
        self.assertTrue(any(tag == "event" and '"ok": false' in value
                            for tag, value in messages if isinstance(value, str)))
        self.assertTrue(any(tag == "log" and "simulated open failure" in value
                            for tag, value in messages if isinstance(value, str)))

    def test_overlapping_session_rejected_without_resetting_stop(self):
        state = K.Session()
        state.request_stop()
        with K._RUN_LOCK, self.assertRaisesRegex(RuntimeError, "already running"):
            K.main(["--help"], session=state)
        self.assertTrue(state.stop.is_set())
        self.assertFalse(state.started)

    def test_help_and_parse_errors_use_supplied_log(self):
        for argv, expected in ((["--help"], 0), (["--invalid-option"], 2)):
            output = io.StringIO()
            with self.subTest(argv=argv), self.assertRaises(SystemExit) as error:
                K.main(argv, log=output)
            self.assertEqual(error.exception.code, expected)
            self.assertIn("usage:", output.getvalue())
            self.assertIsNot(K.current_session().log, output)
            self.assertFalse(K._RUN_LOCK.locked())


class CaptureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "dump.bin"
        self.path.write_bytes(b"previous complete dump")
        self.part = self.root / "dump.bin.part"
        self.part.write_bytes(b"previous partial dump")
        self.preamble = bytes(K.ONESHOT_ECHO) + bytes([K.SYNC]) * K.PREAMBLE_LEN
        mock_transport = patch.object(K, "KlineBSL")
        self.k = mock_transport.start().return_value
        self.addCleanup(mock_transport.stop)
        self.k.handshake.return_value = True
        self.k.start_monitor.return_value = (True, "ready")
        self.k.retries_used = 0

    def capture(self, *args, output=None):
        events = io.StringIO()
        rc = K.main(["--port", "FAKE", "--progress", "json", "--backup-dir", str(self.root),
                     "--out", str(output or self.path), *args], log=io.StringIO(), events=events)
        result = json.loads(events.getvalue().splitlines()[-1])
        self.assertEqual(result["event"], "result")
        self.assertEqual(result["ok"], rc == 0)
        return result

    def record_capture(self, payload, limit=None, *, directory=None, reference=None, raw=None):
        self.k.oneshot.return_value = self.preamble + payload if raw is None else raw
        self.state = K.Session(log=io.StringIO(), events=io.StringIO())
        args = ["--oneshot", "--port", "FAKE", "--progress", "json", "--job-summary",
                "--out", str(self.path), "--backup-dir", str(self.root),
                "--read-record-dir", str(directory or self.root)]
        if limit is not None:
            args += ["--limit", str(limit)]
        if reference is not None:
            args += ["--reference", str(reference)]
        code = K.main(args, session=self.state)
        self.assertEqual(code, self.state.outcome["exit_code"])
        return self.state.read_record_path

    def test_absent_unsynced_and_unsaved_payload_never_create_a_receipt(self):
        self.assertIsNone(self.record_capture(b"", raw=b"no sync"))
        self.assertIsNone(self.record_capture(b""))
        self.path = self.root / "nonexistent" / "capture"
        self.assertIsNone(self.record_capture(b"12", 2))
        self.assertEqual(K.read_record.list_records(self.root), [])

    def test_receipt_io_failure_keeps_full_or_partial_result(self):
        for body, outcome, code in ((b"123", "read_complete", 0), (b"12", "partial_capture", 1)):
            with self.subTest(body=body):
                self.assertIsNone(self.record_capture(body, 3, directory=self.root / "missing"))
                summary = self.state.outcome
                self.assertEqual((summary["status"], summary["exit_code"]), (outcome, code))
                self.assertEqual(summary["read_record_error"], "record_io")
                self.assertEqual(Path(summary["path"]).read_bytes(), body)

    def test_only_opted_in_oneshot_produces_a_new_record(self):
        self.k.oneshot.return_value = self.preamble + b"123"
        self.capture("--oneshot", "--limit", "3")
        self.assertEqual(K.read_record.list_records(self.root), [])
        with self.assertRaises(SystemExit), patch.object(K, "find_port") as port:
            K.main(["--mon-read", "0", "--read-record-dir", str(self.root)], log=io.StringIO())
        port.assert_not_called()

    def test_missing_reference_cannot_be_created_by_a_short_capture(self):
        # dump.bin.part already exists, so the next recovery filename is numbered.
        ref = self.root / "dump.bin_1.part"
        row = K.read_record.load_record(self.record_capture(b"ab", 4, reference=ref))
        self.assertEqual(row["reference_status"], "unavailable")
        self.assertFalse(ref.exists())
        self.assertEqual(Path(row["path"]).read_bytes(), b"ab")

    def test_receipt_detects_substitution_and_contradictory_claims(self):
        ref = self.root / "baseline"
        ref.write_bytes(b"abcd")
        path = self.record_capture(b"ab", 4, reference=ref)
        row = K.read_record.load_record(path)
        self.assertEqual(row["reference_status"], "match")
        self.assertEqual(row["status"], "partial")
        self.assertEqual(row["reference"]["compared_bytes"], 2)
        K.read_record.verify_capture(row)
        K.read_record.verify_reference(row)
        for invalid in (dict(row, status="full"), dict(row, sha256="0" * 64),
                        dict(row, limit=None, reference_scope="whole", requested_bytes=K.FLASH_SIZE,
                             short_by=K.FLASH_SIZE - 2)):
            with self.assertRaises(job_record.RecordError):
                K.read_record.validate(invalid)
        ref.write_bytes(b"abxd")
        with self.assertRaises(job_record.RecordError) as changed:
            K.read_record.verify_reference(row)
        self.assertEqual(changed.exception.code, "reference_changed")
        moved = self.root / "moved"
        Path(row["path"]).rename(moved)
        try:
            Path(row["path"]).symlink_to(moved)
        except OSError:
            return  # Windows may restrict creating symbolic links.
        with self.assertRaises(job_record.RecordError) as linked:
            K.read_record.verify_capture(row)
        self.assertEqual(linked.exception.code, "capture_unavailable")
        K.read_record.verify_capture(row, moved)

    def test_receipt_checks_changes_within_one_timestamp_source(self):
        path = self.record_capture(b"data", 4)
        actual = os.fstat

        def shifted(info):
            return Mock(st_ino=info.st_ino, st_dev=info.st_dev, st_nlink=info.st_nlink,
                        st_size=info.st_size, st_mtime_ns=info.st_mtime_ns,
                        st_ctime_ns=info.st_ctime_ns + 1)

        with patch.object(os, "fstat", lambda fd: shifted(actual(fd))):
            K.read_record.verify_capture(K.read_record.load_record(path))
        initial = os.lstat(path)
        with patch.object(os, "lstat", side_effect=[initial, shifted(initial)]), \
                self.assertRaisesRegex(job_record.RecordError, "file changed"):
            K.read_record.load_record(path)

    def test_equal_size_reference_cannot_claim_match_with_different_digest(self):
        ref = self.root / "baseline"
        ref.write_bytes(b"bb")
        row = K.read_record.load_record(self.record_capture(b"aa", 2, reference=ref))
        self.assertEqual(row["reference_status"], "different")
        row["reference_status"] = "match"
        with self.assertRaises(job_record.RecordError):
            K.read_record.validate(row)

    def test_full_extent_explicit_limit_is_still_a_range_capture(self):
        data = bytes(K.FLASH_SIZE)
        for limit in (0, K.FLASH_SIZE):
            row = K.read_record.load_record(self.record_capture(data, limit))
            self.assertEqual(row["status"], "limited")
            self.assertEqual(row["requested_bytes"], K.FLASH_SIZE)
            self.assertEqual(row["limit"], limit)
            self.assertEqual(row["reference_scope"], "prefix" if limit else "whole")

    def test_receipt_collision_cannot_replace_an_existing_file(self):
        import uuid
        ident = uuid.uuid4()
        existing = self.root / (K.read_record.PREFIX + str(ident) + ".json")
        existing.write_bytes(b"keep this file")
        with patch.object(K.read_record.uuid, "uuid4", return_value=ident):
            self.assertIsNone(self.record_capture(b"ab", 2))
        self.assertEqual(self.state.outcome["exit_code"], 0)
        self.assertEqual(self.state.outcome["read_record_error"], "record_io")
        self.assertEqual(existing.read_bytes(), b"keep this file")
        self.assertEqual(self.path.read_bytes(), b"ab")

    def test_process_loss_before_or_after_atomic_receipt_publication(self):
        folder = self.root / "receipts"
        folder.mkdir()
        child = """
import os, sys
from openm74 import read_record as r
operation = "rename" if os.name == "nt" else "link"
publish = getattr(r.os, operation)
def stop(*args):
    if sys.argv[1] == "after":
        publish(*args)
    os._exit(82)
setattr(r.os, operation, stop)
r.save(sys.argv[2], os.path.realpath(sys.argv[3]),
       dict(bytes=1, sha256="A"*64, reference_status="not_requested"),
       dict(status="read_complete", exit_code=0), 1, None)
"""
        for when in ("before", "after"):
            run = subprocess.run([sys.executable, "-c", child, when, folder, self.path],
                                 check=False)
            self.assertEqual(run.returncode, 82)
            rows = K.read_record.list_records(folder)
            if when == "before":
                self.assertEqual(rows, [])
            else:
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0][1]["status"], "limited")

    def test_existing_outputs_survive_sync_and_rename_errors_on_each_path(self):
        for seg in range(K.SEG_LO, K.SEG_HI + 1):
            (self.root / ("seg_%02X.bin" % seg)).write_bytes(bytes([seg]) * 65536)
        self.k.oneshot.return_value = self.preamble + b"test"
        self.k.mon_read.return_value = b"test"
        before = set(self.root.iterdir())
        for operation in (("--stitch",), ("--oneshot", "--limit", "4"),
                          ("--mon-read", "0", "--len", "4", "--no-calibrate")):
            for failure in ("fsync", "replace"):
                with self.subTest(operation=operation, failure=failure), \
                        patch.object(K.os, failure, side_effect=OSError("disk failure")):
                    result = self.capture(*operation)
                    self.assertEqual(result["reason"], "output_error")
                    self.assertEqual(self.path.read_bytes(), b"previous complete dump")
                    self.assertEqual(self.part.read_bytes(), b"previous partial dump")
                    self.assertEqual(set(self.root.iterdir()), before)
            result = self.capture(*operation)
            self.assertTrue(result["ok"])
            expected = (b"".join(bytes([seg]) * 65536 for seg in range(K.SEG_LO, K.SEG_HI + 1))
                        if operation == ("--stitch",) else b"test")
            self.assertEqual(self.path.read_bytes(), expected)
            self.assertEqual(self.part.read_bytes(), b"previous partial dump")
            self.path.write_bytes(b"previous complete dump")

    def test_read_reports_reference_status_for_its_actual_address_range(self):
        reference = self.root / "ref.bin"
        reference.write_bytes(b"abcdefgh")
        self.k.mon_read.return_value = b"de"
        for addr, status in ((K.FLASH_BASE + 3, "match"), (K.FLASH_BASE, "different"),
                             (K.FLASH_BASE - 5, "out_of_range")):
            result = self.capture("--mon-read", hex(addr), "--len", "2", "--no-calibrate",
                                  "--reference", str(reference))
            self.assertTrue(result["ok"])
            self.assertEqual(result["reference_status"], status)

        for data, status in ((b"ab", "match"), (b"xx", "different")):
            self.k.oneshot.return_value = self.preamble + data
            result = self.capture("--oneshot", "--limit", "2", "--reference", str(reference))
            self.assertTrue(result["ok"])
            self.assertEqual(result["reference_status"], status)
            self.assertEqual(self.path.read_bytes(), data)
        reference.unlink()
        result = self.capture("--oneshot", "--limit", "2", "--reference", str(reference))
        self.assertTrue(result["ok"])
        self.assertEqual(result["reference_status"], "unavailable")

    def test_read_cannot_overwrite_the_reference_then_match_itself(self):
        alias = self.root / "alias.bin"
        os.link(self.path, alias)
        with patch.object(K, "find_port", side_effect=AssertionError("port selected")):
            for output in (self.path, alias):
                for op in (("--mon-read", "0"), ("--oneshot",)):
                    result = self.capture(*op, "--reference", str(self.path), output=output)
                    self.assertEqual(result["reason"], "output_is_reference")
                    self.assertEqual(self.path.read_bytes(), b"previous complete dump")

    def test_complete_dump_preserves_symlink_and_target_permissions(self):
        target_dir = self.root / "archive"
        target_dir.mkdir()
        target = target_dir / "actual.bin"
        target.write_bytes(b"old")
        target.chmod(0o640)
        link = self.root / "current.bin"
        try:
            link.symlink_to(Path("archive") / target.name)
        except (OSError, NotImplementedError) as e:
            self.skipTest("symlink creation unavailable: %s" % e)
        self.k.mon_read.return_value = b"next"
        result = self.capture("--mon-read", "0", "--len", "4", "--no-calibrate", output=link)
        self.assertTrue(result["ok"])
        self.assertTrue(link.is_symlink())
        self.assertEqual(target.read_bytes(), b"next")
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFO creation unavailable")
    def test_fifo_output_survives_complete_capture(self):
        fifo = self.root / "read.pipe"
        os.mkfifo(fifo)
        self.k.oneshot.return_value = self.preamble + b"test"
        result = self.capture("--oneshot", "--limit", "4", output=fifo)
        self.assertEqual(result["reason"], "output_error")
        self.assertTrue(stat.S_ISFIFO(fifo.stat().st_mode))

    def test_partial_and_unsynchronized_reads_keep_each_capture(self):
        for body in (b"one", b"two"):
            self.k.oneshot.return_value = self.preamble + body
            result = self.capture("--oneshot", "--limit", "4")
            self.assertFalse(result["ok"])
            self.assertEqual(Path(result["path"]).read_bytes(), body)
        self.assertEqual((self.root / "dump.bin_1.part").read_bytes(), b"one")
        self.assertEqual((self.root / "dump.bin_2.part").read_bytes(), b"two")
        self.assertEqual(self.part.read_bytes(), b"previous partial dump")
        self.assertEqual(self.path.read_bytes(), b"previous complete dump")

        raw_as_output = self.root / "oneshot_raw.bin"
        captures = {}
        for body in (b"no sync", b"still no sync"):
            self.k.oneshot.return_value = body
            result = self.capture("--oneshot", output=raw_as_output)
            self.assertFalse(result["ok"])
            captures[Path(result["path"])] = body
            self.assertFalse(raw_as_output.exists())
        self.assertEqual(len(captures), 2)
        for path, body in captures.items():
            self.assertEqual(path.read_bytes(), body)

    def test_stitch_cannot_replace_one_of_its_segments(self):
        segment = self.root / "seg_C0.bin"
        segment.write_bytes(b"first segment")
        result = self.capture("--stitch", output=segment)
        self.assertEqual(result["reason"], "input_is_output")
        self.assertEqual(segment.read_bytes(), b"first segment")


class StateTests(unittest.TestCase):
    def test_settings_and_output_do_not_leak_between_sessions(self):
        first, second = K.Session(log=io.StringIO()), K.Session(log=io.StringIO())
        with first.activate():
            first.baud_const = 999999
            first.reference = "first.bin"
            first.status_look = 0.01
            first.request_stop()
            K.print("first")
            with second.activate():
                self.assertNotEqual(K.current_session().baud_const, 999999)
                self.assertNotEqual(K.current_session().reference, "first.bin")
                self.assertFalse(K.stop_requested())
                K.print("second")
            self.assertIs(K.current_session(), first)
            self.assertTrue(K.stop_requested())
        self.assertEqual(first.log.getvalue(), "first\n")
        self.assertEqual(second.log.getvalue(), "second\n")

    def test_stop_requested_before_worker_entry_is_preserved(self):
        state = K.Session()
        state.request_stop()
        seen = []
        with patch.object(K, "_main", side_effect=lambda argv: seen.append(K.stop_requested())):
            self.assertEqual(K.main([], session=state), 0)
        self.assertEqual(seen, [True])

    def test_pre_cancelled_write_returns_one_verdict_without_selecting_port(self):
        for args, what in ((["--flash", "image.bin"], "write"),
                           (["--write-selftest", "0xCC5000"], "write-selftest")):
            state = K.Session(log=io.StringIO(), events=io.StringIO())
            state.request_stop()
            with self.subTest(args=args), patch.object(K, "find_port") as port:
                rc = K.main([*args, "--power-line", "dtr", "--progress", "json", "--yes"],
                            session=state)
                self.assertEqual(rc, 1)
                port.assert_not_called()
                result = json.loads(state.events.getvalue())
                self.assertEqual((result["what"], result["ok"], result["wrote_nothing"],
                                  result["reason"]), (what, False, True, "operator_stop"))

    def test_used_session_cannot_reuse_calibration(self):
        state = K.Session(log=io.StringIO())
        with patch.object(K, "_main", return_value=True):
            K.main([], session=state)
        with self.assertRaisesRegex(RuntimeError, "fresh Session"):
            K.main([], session=state)
        self.assertFalse(K._RUN_LOCK.locked())


class JobRecordTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.image = bytes(job_record.IMAGE_BYTES)
        self.source = self.directory / "image.bin"
        self.source.write_bytes(self.image)
        self.writer = job_record.RecordWriter.start(tmp.name, self.source, self.image, "fast")
        self.path = Path(self.writer.path)
        self.backup = self.directory / "backup.bin"
        self.backup.write_bytes(self.image)
        self.writer.target(dict(manuf=1, chipid=2, revision=3, mem_type=3,
                                flash_bytes=len(self.image), modules=[4, 5]))
        self.writer.backup(self.backup, self.image, self.image)
        self.writer.close()

    def test_reject_corrupt_and_inconsistent_history_but_list_it(self):
        valid = self.path.read_text()
        cases = (("status", "complete"), ("id", None), ("schema", True))
        for field, invalid in cases:
            with self.subTest(field=field):
                record = json.loads(valid)
                record[field] = invalid
                self.path.write_text(json.dumps(record))
                with self.assertRaisesRegex(job_record.RecordError, "invalid"):
                    job_record.check_continuation(self.path, self.image)
        record = json.loads(valid)
        record["image"]["path"] = []
        self.path.write_text(json.dumps(record))
        self.assertEqual(job_record.list_records(self.directory)[0][1]["error_code"],
                         "record_invalid")
        self.path.write_text("[" * 2500 + "]" * 2500)
        self.assertEqual(job_record.list_records(self.directory)[0][1]["status"], "unreadable")

    def test_completed_attempt_cannot_be_relabelled_as_unfinished(self):
        writer = job_record.RecordWriter.start(self.directory, self.source, self.image, "fast",
                                              self.path)
        job = K.JobEvidence("write", "fast")
        job.observe("result", dict(what="write", ok=True))
        writer.finish(job.finish(0))
        writer.close()
        data = json.loads(self.path.read_text())
        data["status"] = "interrupted"
        self.path.write_text(json.dumps(data))
        with self.assertRaises(job_record.RecordError) as failure:
            job_record.check_continuation(self.path, self.image)
        self.assertEqual(failure.exception.code, "record_invalid")

    def test_stale_confirmation_and_busy_record_leave_history_unchanged(self):
        raw = self.path.read_bytes()
        reviewed = str(self.path), job_record.digest(raw).lower()
        self.path.write_bytes(raw + b"\n")
        state = K.Session(log=io.StringIO(), events=io.StringIO())
        state.reviewed_record = reviewed
        with patch.object(K, "find_port") as port:
            rc = K.main(["--flash", str(self.source), "--yes", "--continue-job", str(self.path),
                         "--confirm-same-ecu", "--progress", "json"], session=state)
        self.assertEqual(rc, 1)
        self.assertEqual(state.outcome["failure"]["reason"], "record_changed")
        port.assert_not_called()
        with job_record.record_lock(self.path), self.assertRaises(job_record.RecordError) as busy:
            job_record.RecordWriter.start(self.directory, self.source, self.image, "fast",
                                          self.path)
        self.assertEqual(busy.exception.code, "record_busy")
        self.assertEqual(self.path.read_bytes(), raw + b"\n")

    def test_atomic_failure_keeps_old_record_and_original(self):
        before = self.path.read_bytes()
        with patch.object(job_record.os, "replace", side_effect=OSError("disk full")), \
                self.assertRaises(job_record.RecordError):
            job_record.RecordWriter.start(self.directory, self.source, self.image, "fast",
                                          self.path)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.backup.read_bytes(), self.image)

    def test_process_loss_releases_lock_and_retains_last_durable_phase(self):
        child = """
import os, sys
from pathlib import Path
from openm74.job_record import RecordWriter
folder, source, card = sys.argv[1:]
writer = RecordWriter.start(folder, source, Path(source).read_bytes(), "fast", card)
writer.before_erase(0xC02000)
os._exit(73)
"""
        stopped = subprocess.run([sys.executable, "-c", child, self.directory, self.source,
                                  self.path], check=False)
        self.assertEqual(stopped.returncode, 73)
        card = job_record.check_continuation(self.path, self.image)
        self.assertEqual(card["status"], "running")
        self.assertEqual(card["attempts"][-1]["phase"], "erase-requested")
        self.assertIsNone(card["attempts"][-1]["outcome"])
        w = job_record.RecordWriter.start(self.directory, self.source, self.image, "fast",
                                          self.path)
        self.addCleanup(w.close)
        self.assertEqual(w.data["original_backup"], card["original_backup"])

    def test_relative_cli_backup_path_survives_reopening(self):
        w = job_record.RecordWriter.start(self.directory, self.source, self.image, "fast",
                                          self.path)
        self.addCleanup(w.close)
        job = K.JobEvidence("write", "fast")
        # The checkout and the temporary folder can be on different Windows drives.
        job.observe("stage", dict(stage="backup-saved", path=self.backup.name,
                                  bytes=len(self.image), sha256=job_record.digest(self.image)))
        job.observe("result", dict(what="write", ok=True))
        old_dir = os.getcwd()
        try:
            os.chdir(self.directory)
            w.finish(job.finish(0))
        finally:
            os.chdir(old_dir)
        w.close()
        saved = job_record.load_record(self.path)["attempts"][-1]["outcome"]["backup"]["path"]
        self.assertTrue(os.path.isabs(saved))
        self.assertTrue(os.path.samefile(saved, self.backup))

    def test_record_scope_matches_actual_full_write_and_boot_boundary(self):
        self.assertEqual(job_record.IMAGE_BYTES, K.FLASH_SIZE)
        self.assertEqual(job_record.BOOT_BYTES, K.BOOT_END - K.FLASH_BASE)
        self.assertEqual(self.writer.attempt["intended"], dict(
            addr=K.BOOT_END, bytes=K.FLASH_SIZE - (K.BOOT_END - K.FLASH_BASE)))

    def test_failed_final_record_save_preserves_hardware_verdict(self):
        state = K.Session(log=io.StringIO(), events=io.StringIO())
        state.job = K.JobEvidence("write", "fast")
        state.job.observe("result", dict(what="write", ok=True))
        state.record = Mock()
        state.record.finish.side_effect = job_record.RecordError("record_io", "disk full")
        state.record_path = str(self.path)
        state.emit_summary = True
        with state.activate():
            self.assertEqual(K.finish_job(state, 0), 0)
        summary = json.loads(state.events.getvalue().splitlines()[-1])
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["record_error"], "record_io")
        self.assertEqual(state.outcome["record_error"], "record_io")

    def test_unexpected_startup_exception_remains_in_the_job(self):
        state = K.Session(log=io.StringIO())
        with patch.object(K, "find_port", side_effect=RuntimeError("adapter enumeration failed")), \
                self.assertRaisesRegex(RuntimeError, "enumeration failed"):
            K.main(["--flash", str(self.source), "--yes", "--backup-dir", str(self.directory)],
                   session=state)
        record = job_record.load_record(state.record_path)
        failure = record["attempts"][-1]["outcome"]["failure"]
        self.assertEqual(failure["reason"], "session_error")
        self.assertIn("adapter enumeration", failure["message"])
        self.assertTrue(failure["wrote_nothing"])

    def test_first_erase_rechecks_file_and_copy(self):
        w = job_record.RecordWriter.start(self.directory, self.source, self.image, "fast",
                                          self.path)
        self.addCleanup(w.close)
        self.source.write_bytes(b"x" + self.image[1:])
        with self.assertRaises(job_record.RecordError) as changed:
            w.before_erase(0xC02000)
        self.assertEqual(changed.exception.code, "image_changed")
        self.source.write_bytes(self.image)
        self.backup.unlink()
        with self.assertRaises(job_record.RecordError) as lost:
            w.before_erase(0xC02000)
        self.assertEqual(lost.exception.code, "backup_unavailable")
        self.assertNotIn("erase_requested_at", w.attempt)


class CloseTests(unittest.TestCase):
    def make_app(self):
        app = App.__new__(App)
        app._closing = False
        app.busy = True
        app.last_was_write = True
        app.session = K.Session()
        app._worker = Mock()
        app._worker.is_alive.return_value = True
        app.root = Mock()
        app.logfh = Mock()
        app.status = Mock()
        return app

    def test_close_waits_without_deadline_and_drains_before_destroy(self):
        app = self.make_app()
        with patch("openm74.gui.messagebox.askokcancel", return_value=True) as prompt:
            app.on_close()
            app.on_close()                   # repeated clicks must not force exit
        prompt.assert_called_once()
        self.assertTrue(app.session.stop.is_set())
        for _ in range(10):
            app._poll_close()               # a slow sector can exceed any estimate
        app.root.destroy.assert_not_called()
        app.logfh.close.assert_not_called()
        app.busy = False                    # final events have been drained
        app._poll_close()
        app.root.destroy.assert_not_called()  # the worker has not returned yet
        app._worker.is_alive.return_value = False
        app._poll_close()
        app.logfh.close.assert_called_once()
        app.root.destroy.assert_called_once()

    def test_close_after_worker_return_drains_without_a_stop_prompt(self):
        app = self.make_app()
        app._worker.is_alive.return_value = False
        with patch("openm74.gui.messagebox.askokcancel") as prompt:
            app.on_close()
        prompt.assert_not_called()
        self.assertFalse(app.session.stop.is_set())
        app.root.destroy.assert_not_called()
        app.busy = False
        app._poll_close()
        app.root.destroy.assert_called_once()

    def test_close_during_read_waits_for_completion(self):
        app = self.make_app()
        app.last_was_write = False
        with patch("openm74.gui.messagebox.askokcancel", return_value=True):
            app.on_close()
        self.assertTrue(app._closing)
        self.assertFalse(app.session.stop.is_set())
        app.root.destroy.assert_not_called()

    def test_cancel_close_keeps_operation_running(self):
        app = self.make_app()
        with patch("openm74.gui.messagebox.askokcancel", return_value=False):
            app.on_close()
        self.assertFalse(app._closing)
        self.assertFalse(app.session.stop.is_set())
        app.root.after.assert_not_called()
        app.root.destroy.assert_not_called()


class VerdictTests(unittest.TestCase):
    def test_gui_and_shared_outcome_agree_without_arming_resume(self):
        from openm74.i18n import t
        for op, events, rc, expected in (
                ("read", [("read", True, {"reference_status": "match", "bytes": 7})],
                 0, t("job.read_match", 7)),
                ("read", [("read", True, {"reference_status": "not_requested", "bytes": 7})],
                 0, t("job.read_no_reference", 7)),
                ("read", [], 0, t("job.read_incomplete")),
                ("write", [("write", True, {})], 0, t("job.write_incomplete")),
                ("write", [("write", True, {}), ("verify", True, {})], 1,
                 t("job.write_incomplete")),
                ("write", [("write", True, {}), ("verify", True, {})], 0,
                 t("job.final_byte_readback")),
                ("write", [("write", False, {"wrote_nothing": True})], 1, t("job.write_refused"))):
            with self.subTest(op=op, events=events, rc=rc):
                app = App.__new__(App)
                app.job = K.JobEvidence(op)
                app.session = K.Session()
                app._input_controls = []
                app.status, app.resume, app.bar = Mock(), Mock(), {}
                app.resume.get.return_value = False
                app.last_was_write = op == "write"
                for what, ok, fields in events:
                    app.job.observe("result", dict(what=what, ok=ok, **fields))
                app.finish(rc)
                self.assertTrue(app.status.set.call_args.args[0].startswith(expected))
                app.resume.set.assert_not_called()

    def test_failed_write_clears_explicit_resume(self):
        app = App.__new__(App)
        app.session = K.Session()
        app.job = K.JobEvidence("write")
        app.job.erase_requested = True
        app._input_controls = []
        app.last_was_write = True
        app.status, app.resume, app.bar = Mock(), Mock(), {}
        app.resume.get.return_value = True
        app.finish(1)
        app.resume.set.assert_called_once_with(False)

    def test_partial_capture_and_unsaved_target_are_distinct(self):
        for reason, short, expected in (("output_error", None, "read_incomplete"),
                                        (None, 10, "partial_capture")):
            with self.subTest(reason=reason):
                job = K.JobEvidence("read")
                job.observe("result", dict(what="read", ok=False, bytes=6, short_by=short,
                                           sha256="digest" if short else None,
                                           path="capture.part", reason=reason))
                result = job.finish(1)
                self.assertEqual(result["status"], expected)
                self.assertEqual(result["path"], "capture.part" if short else None)
                self.assertEqual(result["exit_code"], 1)

    def test_failed_erase_attempt_overrules_any_untouched_claim(self):
        job = K.JobEvidence("write", tracks_erase=True)
        job.erase_requested = True
        job.observe("result", dict(what="write", ok=False, wrote_nothing=True, written=0))
        self.assertEqual(job.finish(1)["status"], "write_incomplete")

    def test_missing_final_result_changes_shell_status(self):
        for operation, mode, events, code, status in (
                ("write", "reliable", ["write"], 0, "write_incomplete"),
                ("write", "reliable", ["verify", "write"], 0, "write_incomplete"),
                ("write", "fast", ["write"], 1, "write_incomplete"),
                ("read", "fast", ["verify"], 0, "read_incomplete")):
            with self.subTest(events=events):
                state = K.Session(log=io.StringIO(), events=io.StringIO())
                state.job = K.JobEvidence(operation, mode)
                state.emit_summary = True
                with state.activate():
                    for what in events:
                        K.event("result", what=what, ok=True)
                    self.assertEqual(K.finish_job(state, code), 1)
                final = json.loads(state.events.getvalue().splitlines()[-1])
                self.assertFalse(final["ok"])
                self.assertEqual(final["status"], status)
                self.assertEqual(final["exit_code"], 1)


class BuildTests(unittest.TestCase):
    def test_invalid_signature_stops_packaging(self):
        script = Path(__file__).resolve().parents[1] / "tools" / "build_exe.py"
        spec = importlib.util.spec_from_file_location("build_exe", script)
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        with patch.object(builder.subprocess, "call", return_value=1), \
                self.assertRaisesRegex(SystemExit, "refusing to package"):
            builder.check_signature("test.app")


class RangeExportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.left, self.right = self.folder / "left.csv", self.folder / "right.bin"
        self.left.write_bytes(b"ABCDEFGH")
        self.right.write_bytes(b"XBZ")
        paths = [str(self.left), str(self.right)]
        self.cancel = Event()
        self.signatures = [gui.image_signature(path) for path in paths]
        self.digests, _ = gui.compare_local_files(paths, self.cancel)
        self.output = self.folder / "report.csv"
        self.output.write_bytes(b"older report")

    def export(self, target=None):
        gui.export_ranges_csv(str(target or self.output), self.signatures,
                              self.digests, self.cancel)

    def test_large_range_index_spills_and_releases_its_file(self):
        index = gui.DifferenceIndex()
        self.addCleanup(index.close)
        for i in range(10000):
            index.append(2*i, 2*i+1)
        self.assertEqual(index.count, 10000)
        self.assertTrue(index.stream._rolled)
        self.assertEqual(index.get(9999), (19998, 19999))
        self.assertEqual(index.get(0), (0, 1))
        for offset, expected in [(0, 0), (1, None), (18002, 9001), (19998, 9999), (20000, None)]:
            with self.subTest(offset=offset), patch.object(index, "get", wraps=index.get) as probes:
                self.assertEqual(index.containing(offset), expected)
                self.assertLessEqual(probes.call_count, 14)

        index.close()
        index.append(100000, 100001)  # cancelled worker after the window closed
        self.assertTrue(index.stream.closed)
        self.assertEqual(index.count, 10000)

    def test_index_failure_preserves_the_comparison_and_range_export(self):
        index = gui.DifferenceIndex()
        self.addCleanup(index.close)
        with patch.object(index.stream, "write", side_effect=OSError("device full")):
            report = gui.inspect_local_files([str(self.left), str(self.right)], self.cancel,
                                             include_excerpt=True, on_range=index.append)
        self.assertEqual(index.error, "device full")
        self.assertEqual(report[0], self.digests)
        self.assertEqual(report[-1], 0)
        self.export()
        self.assertEqual(len(self.output.read_text().splitlines()), 3)

    def test_csv_tail_joins_last_changed_position(self):
        self.export()
        self.assertEqual(self.output.read_text().splitlines(), [
            "start_hex,end_hex_inclusive,length_bytes", "0x00000000,0x00000000,1",
            "0x00000002,0x00000007,6"])

    def test_direct_paths_and_hardlinks_protected(self):
        alias = self.folder / "alias.csv"
        os.link(self.left, alias)
        self.signatures[0] = gui.image_signature(str(self.left))
        for dest in (self.left, self.right, alias):
            with self.subTest(dest=dest), self.assertRaises(ValueError):
                self.export(dest)
        self.assertEqual(self.left.read_bytes(), b"ABCDEFGH")
        self.assertEqual(self.right.read_bytes(), b"XBZ")
        self.assertEqual(os.stat(self.left).st_ino, os.stat(alias).st_ino)

    def test_symlink_report_rejected(self):
        alias = self.folder / "alias.csv"
        try:
            alias.symlink_to(self.left)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                self.skipTest("symlink privilege unavailable")
            raise
        with self.assertRaises(ValueError):
            self.export(alias)
        self.assertTrue(alias.is_symlink())
        self.assertEqual(self.left.read_bytes(), b"ABCDEFGH")

    def test_stale_sources_or_destination_discard_staged_report(self):
        inspect = gui.inspect_local_files
        for changed in (self.left, self.output):
            with self.subTest(changed=changed):
                def edit_after_read(*args, changed_path=changed, **kwargs):
                    result = inspect(*args, **kwargs)
                    changed_path.write_bytes(b"external edit")
                    return result
                with patch.object(gui, "inspect_local_files", side_effect=edit_after_read), \
                        self.assertRaises(ValueError):
                    self.export()
                self.assertEqual(self.output.read_bytes(),
                                 b"external edit" if changed == self.output else b"older report")
                self.assertFalse(list(self.folder.glob(".openm74-*.tmp")))
                self.left.write_bytes(b"ABCDEFGH")
                self.signatures[0] = gui.image_signature(str(self.left))

    def test_cancel_verification_and_commit_failures_preserve_report(self):
        self.cancel.set()
        self.export()
        self.cancel.clear()
        with patch.object(gui.os, "replace", side_effect=PermissionError), \
                self.assertRaises(PermissionError):
            self.export()
        self.digests[0] = "different reviewed hash"
        with self.assertRaises(ValueError):
            self.export()
        self.assertEqual(self.output.read_bytes(), b"older report")
        self.assertFalse(list(self.folder.glob(".openm74-*.tmp")))


if __name__ == "__main__":
    unittest.main()
