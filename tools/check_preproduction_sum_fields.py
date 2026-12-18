"""Compare the preproduction sum accumulator with four early production controls.

Pass a directory containing the five stock BINs. --ghidra replays four original
RAM initializer records. --report writes the evidence after a successful replay.
"""
import argparse
import hashlib
import itertools
import json
import math
import re
import struct
import subprocess
import tempfile
from pathlib import Path

from check_can_loader_emulation import ghidra_command
from check_preproduction_sum import BASE, SHA256, check
from openm74 import checksum

IMAGES = {
    "I414DA01": SHA256,
    "I414DB02": "5ade0ca25a6ddaacd127611bbb817c9183d082ecb68c512c3c67382b6dfb8e81",
    "I414DC03": "c72729e205489e8429f1aa9632e976c615846b5afdba14872ec86b08c724aeb6",
    "I444CB02": "4166772e7018b36177c426283cd99a3f39720dafa7883c0bee3c85522c542ffe",
    "I444CC03": "cdcc43ea9002cecca45191126cf4472cfb26f767052627310e41a74f0f666a4c",
}
CAL_START, CAL_END = 0x80000, 0x8c000
FIELD = 0x8a28a
RECORD = struct.Struct("<HIII")
REGISTER_COMPARE = re.compile(
    rb"\xd7\x40\x80\x03\xf2([\xf0-\xff])(..)\x42\1(..)", re.DOTALL
)


def comparisons(data, candidates):
    """A page-380 word load and same-register CMP on a mapped calibration page."""
    found = []
    layout = checksum._dpp_layout(data)
    for match in REGISTER_COMPARE.finditer(data, 0, CAL_START):
        if match.start() % 2:
            continue
        ram = int.from_bytes(match[2], "little")
        operand = int.from_bytes(match[3], "little")
        for page in layout.get(operand >> 14, ()):
            physical = (page << 14) | (operand & 0x3fff)
            if physical - BASE in candidates:
                found.append(dict(code=BASE + match.start(), ram=0xe00000 | (ram & 0x3fff),
                                  calibration=physical))
    return found


def reachable(page):
    # At each position the accumulator advances by the total on each page repeat.
    stride = math.gcd(sum(page), 65536)
    residues = {value % stride for value in itertools.accumulate(page, initial=0)}
    return (65536 // stride) * len(residues)


def fields(data, software):
    candidates = set()
    for off in range(CAL_START, CAL_END - 3, 2):
        value, inverse = struct.unpack_from("<HH", data, off)
        if value ^ inverse == 0xffff:
            candidates.add(off)
    matches = comparisons(data, candidates)
    params = checksum.find_params(data)
    if software == "I414DA01":
        if matches or params is not None:
            raise ValueError("unexpected production field evidence in I414DA01")
    else:
        if (len(matches) != 1 or matches[0]["calibration"] != BASE + FIELD or
                params is None or params.field != FIELD or not checksum.verify(data, params)):
            raise ValueError(f"{software}: production controls disagree")
        # Withhold just the real field or the same-register compare. Other word/
        # inverse pairs still exist. Neither negative control may identify a field.
        wrong_register = bytearray(data)
        wrong_register[matches[0]["code"] - BASE + 9] ^= 1
        if (len(candidates) <= 1 or comparisons(data, candidates - {FIELD})
                or comparisons(wrong_register, candidates)):
            raise ValueError(f"{software}: negative control unexpectedly succeeded")
    expected_callee = 0xc4e6ae if software == "I414DA01" else matches[0]["code"] - 20
    return dict(sha256=IMAGES[software], caller=comparison_caller(data, expected_callee),
                aligned_calibration_pairs=len(candidates),
                comparisons=matches, bytes_at_production_field=data[FIELD:FIELD + 4].hex())


def entry_pointers(data):
    entry = 0xc29c6e
    segment, offset = divmod(entry, 0x10000)
    page, displacement = divmod(entry, 0x4000)
    aliases = {}
    for index in range(4):
        word = displacement | (index << 14)
        aliases[hex(word)] = [BASE + at for at in range(0, len(data), 2)
                              if data.startswith(struct.pack("<H", word), at)]
    if list(aliases.values()) != [[0xc02176, 0xc3576e], [0xc2195e, 0xc3c110, 0xc3c1c8], [], []]:
        raise ValueError("unexpected aligned entry aliases")
    encodings = {
        "linear24_le": entry.to_bytes(3, "little"),
        "linear32_le": struct.pack("<I", entry),
        "segment8_offset16": struct.pack("<BH", segment, offset),
        "segment16_offset16": struct.pack("<HH", segment, offset),
    }
    for alias in aliases:
        word = int(alias, 16)
        encodings[f"offset_{alias}_page"] = struct.pack("<HH", word, page)
        encodings[f"page_offset_{alias}"] = struct.pack("<HH", page, word)
    counts = {name: data.count(pattern) for name, pattern in encodings.items()}
    if any(counts.values()):
        raise ValueError("possible packed entry pointer")
    return dict(entry=entry, page=page, offset=displacement, aligned_operands=aliases,
                whole_image_packed_matches=counts)


def comparison_caller(data, expected_callee):
    # Three consecutive guarded calls in a fixed order. The conditional operands
    # and actual callees may move. The independent bit selectors and tails may not.
    parts = []
    for bit, tail in ((0x50, 0x5e), (0x70, 0x7e), (0x90, 0x9e)):
        parts.append(re.escape(bytes.fromhex("d180 9a8606") + bytes([bit]))
                     + rb"\x9a.\x02.\xda(...)" + re.escape(bytes([0xd1, 0x80, tail, 0x86])))
    matches = [m for m in re.finditer(b"".join(parts), data[:CAL_START], re.S)
               if m.start() % 2 == 0 and len(set(m.groups())) == 3]
    if len(matches) != 1:
        raise ValueError("ambiguous caller fingerprint")
    match = matches[0]
    targets = [segment << 16 | offset for segment, offset in
               (struct.unpack("<BH", operand) for operand in match.groups())]
    if targets[-1] != expected_callee:
        raise ValueError("caller leads to a different comparison function")
    return dict(start=BASE + match.start(), targets=targets, call=BASE + match.start(3) - 1)


def segment_sum(data):
    # Derive the physical intervals from the actual EXTS setup and verify every
    # loop body, signedness and back-edge distance. The count is inclusive.
    start = 0x49d44
    body = bytes.fromhex("dc0c a99b c09e 002e 08b1 18c0 28d1 9df8")
    if data[start:start + 2] != bytes.fromhex("e002"):
        raise ValueError("missing zero sum seed")
    cursor = start + 2
    intervals = []
    total = 0
    for segment in range(0xc0, 0xc9):
        setup = bytes.fromhex("e00b e6fc") + struct.pack("<H", segment) + bytes.fromhex("e6fd")
        if data[cursor:cursor + len(setup)] != setup:
            raise ValueError("unexpected segment setup")
        limit, = struct.unpack_from("<H", data, cursor + 8)
        if data[cursor + 10:cursor + 26] != body:
            raise ValueError("unexpected segment checksum loop")
        base = segment << 16
        contribution = sum(data[base - BASE:base - BASE + limit + 1]) & 65535
        total = (total + contribution) & 65535
        intervals.append(dict(start=base, end_exclusive=base + limit + 1, sum=contribution))
        cursor += 26
    if data[cursor:cursor + 2] != bytes.fromhex("db00") or total != 0x2af9:
        raise ValueError("unexpected checksum routine end or result")
    if (data[0x16dc0:0x16dcc] != bytes.fromhex("dac4449d d7400200 f6f22a3c")
            or data[0x515b8:0x515bc] != bytes.fromhex("e6022203")
            or data[0x4e6ca:0x4e6d8] != bytes.fromhex("f2fd58bd d7400200 42fd2a3c 2d07")):
        raise ValueError("checksum producer, working DPP2 or comparison changed")
    field = (0x322 << 14) | (0xbd58 & 0x3fff)
    value, = struct.unpack_from("<H", data, field - BASE)
    inverse, = struct.unpack_from("<H", data, field - BASE + 8)
    if value != 0x862b or value ^ inverse != 0xffff:
        raise ValueError("unexpected reference or surrounding data")
    return dict(routine=BASE + start, store=0xc16dc8, compared_word=0xbc2a,
                comparison=0xc4e6d2, field=field, stored=value, computed=total,
                inverse_at_distance_8=inverse, intervals=intervals)


def initializer(data):
    start, end = 0x54d70, 0x57ae2
    if (data[0x4b36a:0x4b372] != bytes.fromhex("e6f6704d e6f7c500")
            or data[0x4b41a:0x4b420] != bytes.fromhex("06f60e00 0da9")
            or data[0x54c2c:0x54c32] != bytes.fromhex("ecfa ecf9 db00")
            or data[end:end + 2] != bytes(2)):
        raise ValueError("record start, stride, callback thunk or terminator changed")
    found = {}
    for at in range(start, end, RECORD.size):
        tag, dest, src, size = RECORD.unpack_from(data, at)
        if not size or tag & 255 not in (1, 2):
            raise ValueError(f"unexpected record at {at:#x}")
        if ((tag & 255 == 2 and src)
                or (tag & 255 == 1 and not BASE <= src < BASE + len(data))):
            raise ValueError(f"unexpected record source at {at:#x}")
        for target in (0xbb96, 0xbc2c, 0xc234, 0xc236, 0xe00c04):
            if dest <= target < dest + size:
                if target in found:
                    raise ValueError(f"overlapping records at {target:#x}")
                found[target] = dict(record=BASE + at, tag=tag, start=dest,
                                     end_exclusive=dest + size, source=src)
    if [found[x]["record"] for x in sorted(found)] != [
            0xc57a3a, 0xc57a48, 0xc578a4, 0xc578a4, 0xc57ac6]:
        raise ValueError("unexpected coverage of reviewed words")
    return dict(start=BASE + start, terminator=BASE + end, records=(end - start) // RECORD.size,
                targets={hex(k): found[k] for k in sorted(found)})


def replay(image, executable):
    command = ghidra_command(executable)
    script = Path(__file__).resolve().parent / "ghidra/CheckPreproductionSumFields.java"
    with tempfile.TemporaryDirectory(prefix="openm74-preproduction-fields-") as temp:
        process = subprocess.run([
            str(command), temp, "fields", "-import", str(image.resolve()), "-readOnly",
            "-noanalysis", "-loader", "BinaryLoader", "-loader-baseAddr", "0xc00000",
            "-processor", "C166:LE:16:default", "-cspec", "tasking", "-scriptPath",
            str(script.parent), "-postScript", script.name,
        ], text=True, capture_output=True, timeout=600)
    log = process.stdout + process.stderr
    marker = ("PREPRODUCTION_FIELDS_PASS clears=3 adjacent_copy=1 guards=8 "
              "entry_aliases=5 native_sum_bytes=569344 comparisons=2")
    if process.returncode or marker not in log or "ERROR" in log or "uninitialized" in log.lower():
        raise ValueError(f"native replay failed: {log[-4000:]}")
    root = command.parent.parent
    decoder, = (root / "Ghidra").rglob("c166.sla")
    properties = (root / "Ghidra/application.properties").read_text()
    version = re.search(r"^application.version=(.+)$", properties, re.M)[1]
    def sha256(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    return dict(result=marker, ghidra=version, script_sha256=sha256(script),
                parent_script_sha256=sha256(script.with_name("CheckResetPreparation.java")),
                shim_sha256=sha256(script.with_name("EmulateCanLoader.java")),
                located_decoder_sla_sha256=sha256(decoder))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--ghidra", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.report and not args.ghidra:
        parser.error("--report requires --ghidra")
    report = {"scope": "Five exact stock images. Static field and pointer searches; four original "
                       "RAM initializer records, full ROM sum and equality branch in emulation. "
                       "No scheduling, hardware or exhaustive indirect control-flow model.",
              "images": []}
    for software, digest in IMAGES.items():
        path = args.directory / (software + ".bin")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"{software}: unexpected image")
        report["images"].append(dict(software=software, **fields(data, software)))
        if software == "I414DA01":
            check(data)
            report["initializer"] = initializer(data)
            report["entry_pointers"] = entry_pointers(data)
            report["segment_sum"] = segment_sum(data)
            report["reachable_accumulators"] = reachable(data[:0x4000])
            if report["reachable_accumulators"] != 65536 or reachable(bytes(0x4000)) != 1:
                raise ValueError("page replay reachability control failed")
    if args.ghidra:
        report.update(replay(args.directory / "I414DA01.bin", args.ghidra))
    if args.report:
        args.report.write_text(json.dumps(report, indent=2) + "\n")
    print("4 production controls; I414DA01 reference 0x862b, segment sum 0x2af9; BC2C use unknown")
    if args.ghidra:
        print(report["result"])


if __name__ == "__main__":
    main()
