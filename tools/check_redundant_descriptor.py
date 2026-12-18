#!/usr/bin/env python3
"""Execute synthetic redundant-descriptor scenarios for one reviewed image; no ECU I/O."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

from check_application_reset import IMAGE_SHA256
from check_can_loader_emulation import ghidra_command

SCRIPT = Path(__file__).parent / "ghidra/CheckRedundantDescriptor.java"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--ghidra", type=Path)
    parser.add_argument("--report", type=Path, help="metadata/addresses, no firmware export")
    args = parser.parse_args(argv)
    if args.report and args.report.resolve() == args.image.resolve():
        parser.error("report must not overwrite the input image")
    try:
        digest = hashlib.sha256(args.image.read_bytes()).hexdigest()
        if digest != IMAGE_SHA256:
            raise ValueError("unreviewed image; use the exact reviewed I444GI04")
        command = ghidra_command(args.ghidra)
        with tempfile.TemporaryDirectory(prefix="openm74-redundant-descriptor-") as scratch:
            run = subprocess.run([
                str(command), scratch, "scratch", "-import", str(args.image.resolve()),
                "-loader", "BinaryLoader", "-loader-baseAddr", "0xc00000",
                "-processor", "C166:LE:16:default", "-cspec", "tasking", "-readOnly",
                "-noanalysis", "-scriptPath", str(SCRIPT.parent.resolve()),
                "-postScript", SCRIPT.name,
            ], capture_output=True, text=True, timeout=180)
        output = run.stdout + run.stderr
        results = re.findall(r"REDUNDANT_RESULT=(\{.*\})", output)
        if (run.returncode or "ERROR" in output or "uninitialized" in output.lower()
                or len(results) != 1
                or output.count("PASS redundant descriptor;") != 1
                or re.findall(r"IMAGE_SHA256=([0-9a-f]{64})", output) != [digest]):
            lines = output.splitlines()
            errors = [line for line in lines if "ERROR" in line or "Exception" in line]
            raise ValueError("Ghidra survey failed\n" + "\n".join(errors[:6] + lines[-8:]))
        evidence = json.loads(results[0])
        expected = []
        rows = (
            (0x55D4, [(0, -1, False, 0, 0, 52, 0), (255, -1, False, 1, 0, 21, 0),
                      (0, 0, False, 0, 2, 70, 21), (0, 1, False, 0, 2, 70, 21),
                      (0, 2, False, 0, 2, 70, 21), (0, 0, True, 0, 3, 106, 63)]),
            (0x569C, [(0, -1, False, 0, 0, 86, 0), (255, -1, False, 1, 0, 66, 0),
                      (0, 0, False, 0, 0, 86, 0), (0, 1, False, 0, 0, 86, 0),
                      (0, 2, False, 0, 0, 86, 0)]),
        )
        for descriptor, scenarios in rows:
            for fill, valid, dropped, defaults, result, reads, writes in scenarios:
                expected.append(dict(descriptor=descriptor, fill=fill, valid_copy=valid,
                                     field_at_return=(165 if descriptor == 0x55D4 or fill == 255
                                                      else (81 + valid if valid >= 0 else 0)),
                                     write_effects_dropped=dropped, defaults=defaults,
                                     result=result, reads=reads, writes=writes, delays=writes))
        if evidence != dict(cases=11, remaining_reads_per_tail=45, outcomes=expected):
            raise ValueError("unexpected scenario results")
        modules = list((command.parent.parent / "Ghidra").rglob("c166.sla"))
        decoder_hash = (hashlib.sha256(modules[0].read_bytes()).hexdigest()
                        if len(modules) == 1 else None)
        evidence.update(parent_script_sha256=hashlib.sha256(
                            SCRIPT.with_name("CheckResetPreparation.java").read_bytes()).hexdigest(),
                        located_decoder_sla_sha256=decoder_hash, image_sha256=digest,
                        script_sha256=hashlib.sha256(SCRIPT.read_bytes()).hexdigest(),
                        shim_sha256=hashlib.sha256(
                            SCRIPT.with_name("EmulateCanLoader.java").read_bytes()).hexdigest(),
                        scope="Synthetic serial-memory array with replaced read/write/delay calls; "
                              "Actual defaults and data reads to 0xC0327E. "
                              "No device I/O, flash physics, timing, reset or full startup.")
        if args.report:
            args.report.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        print("PASS 11 redundant descriptor cases; synthetic serial-memory effects")
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f"redundant-descriptor check failed: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
