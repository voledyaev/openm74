#!/usr/bin/env python3
"""Identify the storage-field page override and byte read without executing the handler."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

from check_application_reset import IMAGE_SHA256
from check_can_loader_emulation import ghidra_command


def immediate_extp(word):
    # Infineon C166 Instruction Set Manual, EXTP #pag, #irang2 (printed p. 79).
    # Bits 5..4 encode one to four following instructions, page is little-endian.
    if len(word) != 4 or word[0] != 0xD7 or (word[1] & 0xCF) != 0x40 or word[3] > 3:
        raise ValueError("outside the reviewed immediate EXTP encoding")
    return int.from_bytes(word[2:], "little"), 1 + ((word[1] >> 4) & 3)


def check_with_ghidra(executable, image, ram_address):
    command = ghidra_command(executable)
    modules = list((command.parent.parent / "Ghidra").rglob("c166.sla"))
    if len(modules) != 1:
        raise ValueError("expected one installed c166.sla in the selected Ghidra tree")
    decoder_hash = hashlib.sha256(modules[0].read_bytes()).hexdigest()
    script = Path(__file__).parent / "ghidra" / "CheckStorageFieldOpcode.java"
    with tempfile.TemporaryDirectory(prefix="openm74-field-") as scratch:
        run = subprocess.run([
            str(command), scratch, "survey", "-import", str(image.resolve()),
            "-readOnly", "-noanalysis", "-loader", "BinaryLoader",
            "-loader-baseAddr", "0xc00000", "-processor", "C166:LE:16:default",
            "-cspec", "tasking", "-scriptPath", str(script.parent.resolve()),
            "-postScript", script.name,
        ], capture_output=True, text=True, timeout=120)
    output = run.stdout + run.stderr
    results = re.findall(r"STORAGE_FIELD_RESULT=([^\r\n(]+)", output)
    accesses = re.findall(r"STORAGE_FIELD_ACCESS=([^\r\n(]+)", output)
    if (run.returncode or "ERROR" in output
            or re.findall(r"IMAGE_SHA256=([0-9a-f]{64})", output) != [IMAGE_SHA256]
            or [access.strip() for access in accesses] != ["cmpb RL2,0x23e3 length=4"]
            or [result.strip() for result in results] != ["extp 0x380, #0x1 length=4"]):
        raise ValueError(f"Ghidra check failed for {decoder_hash}: {results}, {accesses}")
    print(f"Ghidra confirms length and operands; c166.sla SHA256 {decoder_hash}")
    return {
        "script_sha256": hashlib.sha256(script.read_bytes()).hexdigest(),
        "image_sha256": IMAGE_SHA256,
        "located_decoder_sla_sha256": decoder_hash,
        "scope": "Bounded static disassembly of the page override and one byte comparison. "
                 "The physical address is derived from the instruction operands. "
                 "No instruction execution, field interpretation or hardware validation.",
        "address": "0xc13ffe",
        "instruction": results[0].strip(),
        "next_address": "0xc14002",
        "access": accesses[0].strip(),
        "read_address": hex(ram_address),
        "read_width_bytes": 1,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--ghidra", type=Path, metavar="HEADLESS",
                        help="also check decoding with this analyzeHeadless executable")
    parser.add_argument("--report", type=Path, help="write metadata from a successful Ghidra run")
    args = parser.parse_args()
    if args.report and (not args.ghidra or args.report.resolve() == args.image.resolve()
                        or (args.report.exists() and args.image.exists()
                            and args.report.samefile(args.image))):
        parser.error("--report requires --ghidra and a path distinct from the input image")
    try:
        data = args.image.read_bytes()
        if hashlib.sha256(data).hexdigest() != IMAGE_SHA256:
            raise ValueError("expected the reviewed stock I444GI04")
        pc = 0xC13FFE
        offset = pc - 0xC00000
        encoding = data[offset:offset + 4]
        page, count = immediate_extp(encoding)
        if (page, count) != (0x380, 1):
            raise ValueError("unexpected page or instruction range")
        print(f"{pc:#x}: EXTP page={page:#x}, following instructions={count}, "
              f"next instruction at {pc + len(encoding):#x}")
        # CMPB direct register, absolute memory (manual: 43 RR MM MM).
        access = data[offset + 4:offset + 8]
        if len(access) != 4 or access[:2] != bytes((0x43, 0xF4)):
            raise ValueError("expected a direct byte comparison against RL2")
        logical = int.from_bytes(access[2:], "little")
        ram_address = (page << 14) | (logical & 0x3FFF)
        if ram_address != 0xE023E3:
            raise ValueError("unexpected memory operand")
        print(f"CMPB reads one byte at {ram_address:#x} and compares it with RL2")
        if args.ghidra:
            report = check_with_ghidra(args.ghidra, args.image, ram_address)
            if args.report:
                args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f"storage-field encoding check failed: {exc}\n")


if __name__ == "__main__":
    main()
