"""Offline acceptance fixture, immutable local inputs and pre-port refusal."""
from importlib.util import module_from_spec, spec_from_file_location
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openm74 import job_record as records, klinebsl as engine


script = Path(__file__).resolve().parents[1] / "tools" / "prepare_usability_trial.py"
spec = spec_from_file_location("prepare_usability_trial", script)
trial = module_from_spec(spec)
spec.loader.exec_module(trial)


class UsabilityTrialTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.card = trial.prepare_trial(self.directory)
        self.record = records.load_record(self.card)
        self.image = Path(self.record["image"]["path"]).read_bytes()

    def test_real_paths_and_two_outcomes_survive_reopen(self):
        self.assertIs(self.record["trial"], True)
        files = list(self.directory.rglob("*.bin"))
        self.assertEqual(len(files), 5)
        self.assertTrue(all(records.is_trial_image(path.read_bytes()) for path in files))
        self.assertFalse(records.is_trial_image(bytes(records.IMAGE_BYTES)))
        first, second = self.record["attempts"]
        self.assertEqual(first["outcome"]["status"], "write_incomplete")
        self.assertEqual(first["outcome"]["written"], 1)
        self.assertEqual(first["last_checked_sector"], engine.BOOT_END)
        self.assertEqual(second["outcome"]["status"], "write_refused")
        self.assertEqual(second["outcome"]["failure"]["reason"], "target_changed")
        self.assertFalse(second["outcome"]["erase_requested"])
        self.assertIsNone(second["last_checked_sector"])
        self.assertEqual(first["backup"], self.record["original_backup"])
        original = Path(first["backup"]["path"]).read_bytes()
        later = Path(second["backup"]["path"]).read_bytes()
        self.assertEqual(first["backup"]["sha256"], records.digest(original))
        self.assertEqual(second["backup"]["sha256"], records.digest(later))
        self.assertNotEqual(later[:records.BOOT_BYTES], original[:records.BOOT_BYTES])
        sector = slice(records.BOOT_BYTES, records.BOOT_BYTES + engine.SECTOR)
        self.assertEqual(later[sector], self.image[sector])
        self.assertNotEqual(original[sector], self.image[sector])
        self.assertNotEqual(later[sector.stop:], self.image[sector.stop:])
        self.assertNotEqual(self.image, (self.directory / "set-b" / "firmware.bin").read_bytes())
        self.assertLess((self.directory / "short.bin").stat().st_size, records.IMAGE_BYTES)

    def test_renamed_training_inputs_are_blocked_without_their_record(self):
        path = self.directory / "renamed.bin"
        path.write_bytes(self.image)
        for args in (["--flash", str(path)], ["--flash", str(path), "--no-backup"],
                     ["--write", str(path), "--addr", "0xc02000", "--image"]):
            with self.subTest(args=args), patch.object(engine, "find_port") as find:
                state = engine.Session(log=io.StringIO())
                result = engine.main(args + ["--yes", "--backup-dir", str(self.directory)],
                                     session=state)
                find.assert_not_called()
                self.assertNotEqual(result, 0)
                self.assertEqual(state.outcome["failure"]["reason"], "trial_only")
                self.assertTrue(state.outcome["failure"]["wrote_nothing"])
                self.assertIsNone(state.record_path)

    def test_intact_trial_refuses_even_explicit_continuation_before_port(self):
        raw = self.card.read_bytes()
        state = engine.Session(log=io.StringIO())
        with patch.object(engine, "find_port") as find_port:
            status = engine.main(["--flash", self.record["image"]["path"], "--yes",
                                  "--continue-job", str(self.card), "--confirm-same-ecu"],
                                 session=state)
        find_port.assert_not_called()
        self.assertEqual(status, 1)
        self.assertEqual(state.outcome["failure"]["reason"], "trial_only")
        self.assertTrue(state.outcome["failure"]["wrote_nothing"])
        self.assertEqual(self.card.read_bytes(), raw)

    def test_missing_or_changed_original_has_specific_offline_reason(self):
        original = Path(self.record["original_backup"]["path"])
        for expected in ("backup_changed", "backup_unavailable"):
            if expected == "backup_changed":
                original.write_bytes(bytes(records.IMAGE_BYTES))
            else:
                original.unlink()
            with self.subTest(expected=expected), self.assertRaises(records.RecordError) as failed:
                records.check_continuation(self.card, self.image)
            self.assertEqual(failed.exception.code, expected)

    def test_repeat_refuses_overwrite_and_independent_kit_reproduces_evidence(self):
        before = self.card.read_bytes()
        with self.assertRaises(FileExistsError):
            trial.prepare_trial(self.directory)
        self.assertEqual(self.card.read_bytes(), before)
        with TemporaryDirectory() as another:
            other = trial.prepare_trial(another)
            old_root = json.dumps(str(self.directory))[1:-1]
            new_root = json.dumps(str(Path(another)))[1:-1]
            self.assertEqual(before.decode("ascii").replace(old_root, new_root),
                             other.read_bytes().decode("ascii"))


if __name__ == "__main__":
    unittest.main()
