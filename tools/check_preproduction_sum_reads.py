#!/usr/bin/env python3
"""Check short C166 page-qualified RAM read forms in the exact I414DA01 image."""
import argparse
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path
import struct

from check_can_loader_emulation import ghidra_command
from check_preproduction_sum import BASE, SHA256
from check_preproduction_sum_fields import RECORD, initializer

ACC = 0xbc2c
NEIGHBOR = 0xbc2a
CODE_END = 0x80000


def reads(data):
    """Recognize straight-line address construction. End a path on any unknown opcode."""
    hits = set()
    for start in range(0, len(data) - 3, 2):
        if data[start] not in (0xe6, 0xe0, 0xd7):
            continue
        regs = {}
        page = None
        remaining = 0
        at = start
        for _ in range(16):
            if at + 4 > len(data):
                break
            op, pair, word = struct.unpack_from("<BBH", data, at)
            dst, src = divmod(pair, 16)
            length = 2
            if op == 0xd7 and pair in (0x40, 0x50, 0x60, 0x70):
                page, remaining = word & 0x3ff, 1 + ((pair >> 4) & 3)
                at += 4
                continue
            if op == 0xdc and dst in (4, 5, 6, 7) and src in regs:
                page, remaining = regs[src] & 0x3ff, 1 + (dst & 3)
                at += 2
                continue
            if op == 0xe6 and dst == 15:
                regs[src] = word
                length = 4
            elif op == 0xe0:
                regs[src] = dst
            elif op == 0xf0:
                if src in regs:
                    regs[dst] = regs[src]
                else:
                    regs.pop(dst, None)
            elif op in (0x06, 0x26) and dst == 15:
                if src in regs:
                    delta = word if op == 0x06 else -word
                    regs[src] = (regs[src] + delta) & 0xffff
                length = 4
            elif op == 0x08 and src <= 7:
                if dst in regs:
                    regs[dst] = (regs[dst] + src) & 0xffff
            elif op == 0x00:
                if dst in regs and src in regs:
                    regs[dst] = (regs[dst] + regs[src]) & 0xffff
                else:
                    regs.pop(dst, None)
            elif op == 0x5c:
                if src in regs:
                    regs[src] = (regs[src] << dst) & 0xffff
            elif op in (0xa8, 0xa9, 0x98, 0x99, 0xd4, 0xf4, 0xf2, 0xf3, 0x42, 0x43):
                direct = op in (0xf2, 0xf3, 0x42, 0x43)
                indexed = op in (0xd4, 0xf4)
                if direct and dst != 15:
                    break
                offset = word if direct else regs.get(src)
                if offset is not None and page is not None:
                    offset += word if indexed else 0
                    width = 1 if op in (0xa9, 0x99, 0xf4, 0xf3, 0x43) else 2
                    hits.add((at, (page << 14) | (offset & 0x3fff), width, direct))
                # Stop at the first read. Do not propagate its value or any postincrement.
                break
            else:
                break
            at += length
            if remaining:
                remaining -= 1
                if not remaining:
                    page = None
    return hits


def covers(address, width, target):
    return address < target + 2 and target < address + width


def check(data):
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("expected exact stock I414DA01")
    found = reads(data[:CODE_END])
    # Independent bounds control: an indexed byte access to the upper byte of the
    # accumulator and the first byte beyond it must be distinguished.
    prefix = bytes.fromhex("e6fb103c e020 dc40")
    target = prefix + bytes.fromhex("f42b1d00")
    beyond = prefix + bytes.fromhex("f42b1e00")
    if (reads(target) != {(8, ACC + 1, 1, False)} or reads(beyond) != {(8, ACC + 2, 1, False)}
            or not covers(ACC + 1, 1, ACC) or covers(ACC + 2, 1, ACC)):
        raise ValueError("register-page/indexed-read control failed")
    # ADD first constructs the target offset. A different explicit page must move the read.
    arithmetic = bytes.fromhex("e6fbff3b 06fb2d00 d7400200 a84b 0000")
    if (reads(arithmetic) != {(12, ACC, 2, False)}
            or reads(arithmetic.replace(b"\x02\x00", b"\x03\x00")) != {(12, 0xfc2c, 2, False)}):
        raise ValueError("computed offset / distinct physical page control failed")
    # The first read uses an immediate base, the next register supplies the page.
    if (0x50b42, 0xbb94, 1, False) not in found:
        raise ValueError("native computed-read control missing")
    hits = sorted((at, addr, size, direct) for at, addr, size, direct in found
                  if covers(addr, size, ACC) or covers(addr, size, NEIGHBOR))
    if hits != [(pc, NEIGHBOR, 2, True) for pc in (0x8f82, 0x9caa, 0x4e6d2)]:
        raise ValueError(f"unexpected overlap in recognized read forms: {hits}")
    for at, addr, size, direct in hits:
        print(f"{BASE + at:#08x}: {addr:#06x} ({size} bytes, "
              f"{'direct' if direct else 'computed'})")
    directory = initializer(data)
    copies = 0
    for at in range(directory["start"] - BASE, directory["terminator"] - BASE, RECORD.size):
        tag, _, source, length = RECORD.unpack_from(data, at)
        if tag & 255 == 1:
            if not BASE <= source < source + length <= BASE + len(data):
                raise ValueError(f"initializer copy source leaves ROM at {BASE + at:#x}")
            copies += 1
    if copies != 789 or directory["records"] - copies != 42:
        raise ValueError("unexpected initializer source counts")
    computed = sum(not row[3] for row in found)
    print(f"Resolved {len(found)} page-qualified read tuples, {computed} computed.")
    return dict(rom_source_copy_records=copies, zero_fill_records=directory["records"]-copies,
                recognized_read_tuples=len(found), computed_read_tuples=computed,
                neighbor_direct_pcs=[hex(BASE + row[0]) for row in hits])


def replay(image, ghidra, evidence):
    script = Path(__file__).resolve().parent / "ghidra/CheckPreproductionSumReads.java"
    executable = ghidra_command(ghidra)
    with tempfile.TemporaryDirectory() as temp:
        run = subprocess.run([
            str(executable), temp, "reads", "-import", str(image.resolve()), "-readOnly",
            "-noanalysis", "-loader", "BinaryLoader", "-loader-baseAddr", "0xc00000",
            "-processor", "C166:LE:16:default", "-cspec", "tasking", "-scriptPath",
            str(script.parent), "-postScript", script.name,
        ], text=True, capture_output=True, timeout=150)
    log = run.stdout + run.stderr
    ranges = re.findall(r"INDEX_RESULT=([0-9a-f]+),([0-9a-f]+),([0-9a-f]+)", log)
    expected = [("c1aaa0", "b954", "bb53"), ("c1b44e", "b97e", "bb7d"),
                ("c30686", "b986", "bb85"), ("c48820", "b9b6", "bbb5"),
                ("c1b7d4", "b976", "bb75")]
    if (run.returncode or "ERROR" in log or "uninitialized" in log.lower()
            or ranges != expected or re.findall(r"IMAGE_SHA256=([0-9a-f]{64})", log) != [SHA256]
            or log.count("SUM_READS_PASS indexed=1280 comparisons=4 accumulation=1") != 1):
        raise ValueError(f"native read replay failed: {log[-3200:]}")

    def digest(file):
        return hashlib.sha256(file.read_bytes()).hexdigest()

    decoder, = (executable.parent.parent / "Ghidra").rglob("c166.sla")
    evidence.update(
        scope="Exact I414DA01. Bounded constant-address forms at aligned offsets below "
              "0x80000, five indexed loads over byte inputs in bounded fixtures, neighbor "
              "comparison and accumulator update. No exhaustive alias or runtime proof.",
        image_sha256=SHA256, script_sha256=digest(script),
        host_script_sha256=digest(Path(__file__)),
        located_decoder_sla_sha256=digest(decoder),
        parent_script_sha256=digest(script.with_name("CheckResetPreparation.java")),
        shim_sha256=digest(script.with_name("EmulateCanLoader.java")),
        indexed=[dict(pc="0x"+pc, first="0x"+lo, last_inclusive="0x"+hi) for pc, lo, hi in ranges],
        indexed_cases=1280, neighbor_comparison_cases=4, accumulator_read_modify_write_cases=1)
    print("PASS native indexed reads, neighboring word comparison and accumulator control")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--ghidra", type=Path)
    parser.add_argument("--report", type=Path, help="archive evidence from a native replay")
    args = parser.parse_args()
    if args.report and (not args.ghidra or args.report.resolve() == args.image.resolve()
                        or (args.report.exists() and args.image.exists()
                            and args.report.samefile(args.image))):
        parser.error("--report requires --ghidra and a path distinct from the input image")
    try:
        result = check(args.image.read_bytes())
        if args.ghidra:
            replay(args.image, args.ghidra, result)
            if args.report:
                args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f"sum-read check failed: {exc}\n")
