#!/usr/bin/env python3
"""Prepare an offline, synthetic interrupted-job handover for a usability trial."""
import argparse
import json
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from openm74 import job_record as records
from openm74.outcome import JobEvidence

CARD_NAME = records.PREFIX + "f9100aa8-8fc5-5af0-b91b-4af747dc5aef.json"
SECTOR = 4096


def prepare_trial(directory):
    """Create the kit in a new or empty directory and return its local record path."""
    dest = Path(directory).absolute()
    dest.mkdir(parents=True, exist_ok=True)
    if any(dest.iterdir()):
        raise FileExistsError(f"Choose an empty output directory: {dest}")

    original = bytearray(bytes(range(256)) * (records.IMAGE_BYTES // 256))
    original[:len(records.TRIAL_PREFIX)] = records.TRIAL_PREFIX
    first = records.BOOT_BYTES + 37
    image = bytearray(original)
    image[first] ^= 0x40
    image[first + 5 * SECTOR] ^= 0x08
    alternate = image.copy()
    alternate[first + 2 * SECTOR] ^= 0x01
    later = bytearray(original)
    later[first] = image[first]
    later[129] ^= 0x04

    source = dest / "set-a" / "firmware.bin"
    backup = dest / "backups" / "original.bin"
    snapshot = dest / "backups" / "attempt-2.bin"
    card = dest / CARD_NAME
    with ExitStack() as rollback, TemporaryDirectory(dir=dest) as scratch:
        for folder in (source.parent, dest / "set-b", backup.parent):
            folder.mkdir()
            rollback.callback(folder.rmdir)

        def create(path, data):
            with path.open("xb") as output:
                rollback.callback(path.unlink)
                output.write(data)

        create(source, image)
        create(dest / "set-b" / "firmware.bin", alternate)
        create(backup, original)
        create(snapshot, later)
        create(dest / "short.bin", original[:SECTOR])

        # Build the attempts separately. A trial never needs an exception to the engine's
        # continuation check. Publish a single, already marked record after both are complete.
        with ExitStack() as writers:
            attempts = []
            for number, (copy, contents) in enumerate(((backup, original), (snapshot, later)), 1):
                workspace = Path(scratch) / str(number)
                workspace.mkdir()
                writer = records.RecordWriter(workspace / CARD_NAME, source, image,
                                               "reliable", continued=False)
                writers.callback(writer.close)
                writer.data["trial"] = True
                writer.flush()
                # Impossible manufacturer value for the measured register, synthetic evidence.
                writer.target(dict(manuf=65535, chipid=0, revision=0, mem_type=0,
                                   flash_bytes=records.IMAGE_BYTES, modules=[0]))
                writer.phase("backup")
                if number == 1:
                    writer.backup(copy, contents, image)
                else:
                    # A mismatching boot hash is discovered after the snapshot was saved,
                    # before the recorded continuation can advance to backup-verified.
                    writer.attempt["backup"] = dict(path=str(copy), bytes=len(contents),
                                                    sha256=records.digest(contents))
                    writer.attempt["boot_sha256"] = records.digest(contents[:records.BOOT_BYTES])
                evidence = JobEvidence("write", "reliable", tracks_erase=True)
                evidence.observe("stage", dict(stage="backup-saved", **writer.attempt["backup"]))
                if number == 1:
                    addr = writer.attempt["intended"]["addr"]
                    writer.phase("writing")
                    evidence.observe("stage", dict(stage="writing", **writer.attempt["intended"]))
                    writer.before_erase(addr)
                    evidence.erase_requested = True
                    writer.sector(addr, "programmed")
                    evidence.observe("progress", dict(op="write", unit="sectors", addr=addr))
                    evidence.observe("result", dict(what="write", ok=False, interrupted=True,
                                                   written=1, reason="operator_stop"))
                else:
                    evidence.observe("result", dict(what="write", ok=False, wrote_nothing=True,
                                                   reason="target_changed"))
                writer.finish(evidence.finish(1))
                attempts.append(writer)

            first_job, second_job = attempts
            data = first_job.data
            data["attempts"].append(second_job.attempt)
            data["status"] = second_job.data["status"]
            for minute, attempt in enumerate(data["attempts"]):
                attempt["started"] = f"2000-01-01T00:0{minute}:00+00:00"
                attempt["finished"] = f"2000-01-01T00:0{minute}:30+00:00"
            data["created"] = first_job.attempt["started"]
            data["updated"] = second_job.attempt["finished"]
            records.check_structure(card, data)
            create(card, (json.dumps(data, indent=2, ensure_ascii=True) + "\n").encode("ascii"))
        rollback.pop_all()
    return card


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", metavar="DIRECTORY", help="new or empty output directory")
    args = parser.parse_args()
    try:
        print(prepare_trial(args.directory))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")


if __name__ == "__main__":
    main()
