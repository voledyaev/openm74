#!/usr/bin/env python3
"""Locate one reviewed I444GI04 RAM byte in application storage descriptors."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import tempfile

from check_application_reset import IMAGE_SHA256
from check_can_loader_emulation import ghidra_command


FLASH = 0xC00000
FIELD = 0xE023E3
# The entry counts and byte lengths come from the corresponding restore models.
TABLES = ((0xC8132C, 58, 1955), (0xC8150C, 23, 1886), (0xC815D4, 23, 88),
          (0xC8169C, 52, 315), (0xC81864, 58, 514), (0xC81A44, 42, 45))


def initializer_layout(image):
    """Decode the reviewed dispatcher's cursor setup and tag-1 branch."""
    def expect(at, encoding):
        wanted = bytes.fromhex(encoding)
        if image[at:at + len(wanted)] != wanted:
            raise ValueError(f"unexpected initializer instruction at file offset {at:#x}")

    def branch(at, opcode):
        if image[at] != opcode:
            raise ValueError(f"unexpected branch at file offset {at:#x}")
        return at + 2 + 2 * struct.unpack_from("<b", image, at + 1)[0]

    # MOV R4,#offset; MOV DPP0,#page; NOP. [R4+] selects DPP0 and fetches a word.
    expect(0x221a, "e6 f4")
    expect(0x221e, "e6 00")
    expect(0x2222, "cc 00 98 54 48 51")  # NOP; MOV R5,[R4+]; CMP R5,#1
    offset, = struct.unpack_from("<H", image, 0x221c)
    page, = struct.unpack_from("<H", image, 0x2220)
    if offset >= 0x4000 or (page << 14 | offset) != 0xC04000:
        raise ValueError("unexpected initializer table address")

    skip = branch(0x2228, 0x2d)  # JMPR Z after comparing R5 with 1
    expect(skip, "06 f4")        # ADD R4,#imm16
    advance, = struct.unpack_from("<H", image, skip + 2)
    if advance != 12 or branch(skip + 4, 0x0d) != 0x2224:
        raise ValueError("tag 1 no longer skips 12 bytes and returns to the next tag")
    # Distinguish that branch from the direct-copy dispatch.
    expect(0x222e, "48 56")      # CMP R5,#6
    if branch(0x2230, 0x2d) != 0x2294:
        raise ValueError("unexpected tag 6 branch")
    return (page << 14 | offset) - FLASH, advance


def initializer_records(image, start, skip):
    """Return the ranges written by the two tags occurring in this table."""
    at = start
    copies = []
    skipped = 0
    while at + 2 <= len(image):
        tag, = struct.unpack_from("<H", image, at)
        at += 2
        if tag == 0:
            return copies, skipped, at - 2
        if tag == 6:
            offset, page, _, _, length = struct.unpack_from("<5H", image, at)
            dest = page << 14 | (offset & 0x3FFF)
            copies.append((dest, dest + length))
            at += 10
        elif tag == 1:
            at += skip
            skipped += 1
        else:
            raise ValueError(f"unexpected initializer tag {tag}")
    raise ValueError("missing initializer terminator")


def check_image(image):
    if hashlib.sha256(image).hexdigest() != IMAGE_SHA256:
        raise ValueError("expected the reviewed stock I444GI04")
    matches = {}
    for table, count, total in TABLES:
        payload = 0
        for row in range(1, count + 1):
            at = table - FLASH + row * 8
            offset, page, length, stored_offset = struct.unpack_from("<HHBxH", image, at)
            if not length or stored_offset != payload:
                raise ValueError(f"inconsistent field offset at {table:#x} row {row}")
            dest = page << 14 | (offset & 0x3FFF)
            if dest <= FIELD < dest + length:
                matches[table, row] = (length, payload + FIELD - dest)
            payload += length
        if payload != total or image[table - FLASH + (count + 1) * 8 + 4]:
            raise ValueError(f"unexpected descriptor boundary at {table:#x}")
    if matches != {(0xC8169C, 36): (1, 283), (0xC81864, 49): (1, 415)}:
        raise ValueError(f"unexpected storage mapping: {matches}")
    for (table, row), (length, off) in matches.items():
        print(f"descriptor {table:#x}, row {row}: {length} byte, payload offset {off}")

    # The storage recovery and consensus fixtures use this slot table, additive
    # header checksum and twelve-byte header. Here the records come from the file.
    field_in_record = 12 + matches[0xC8169C, 36][1]
    for slot in (4, 5, 6):
        at = 0xC82A4A - FLASH + 24 * slot
        base, _, length, count, signature = struct.unpack_from("<4HI", image, at)
        if (length, count) != (512, 16):
            raise ValueError(f"unexpected record geometry in slot {slot}")
        for index in range(count):
            at = 0xCC0000 - FLASH + base + index * length
            words = struct.unpack_from("<128I", image, at)
            if words[0] != signature or (sum(words) - words[2]) & 0xFFFFFFFF != words[2]:
                raise ValueError(f"signature or stored checksum mismatch: slot {slot}, row {index}")
            if image[at + field_in_record] != 0:
                raise ValueError(f"different stored byte: slot {slot}, row {index}")
        print(f"slot {slot}: {count} records match signature and sum; byte {field_in_record} = 0")

    table, skip = initializer_layout(image)
    copies, skipped, end = initializer_records(image, table, skip)
    if (len(copies), skipped, end) != (131, 102, table + 131 * 12 + 102 * 14):
        raise ValueError("unexpected initializer table boundary")
    if any(lo <= FIELD < hi for lo, hi in copies):
        raise ValueError("field covered by direct ROM initializer")
    # The first body contains both a plausible destination for FIELD and an
    # embedded terminator. The real next tag must still be read 14 bytes in.
    copy = struct.pack("<6H", 6, FIELD & 0x3fff, FIELD >> 14, 0, FLASH >> 14, 1)
    control = struct.pack("<H", 1) + copy + copy + bytes(2)
    if initializer_records(control, 0, skip) != ([(FIELD, FIELD + 1)], 1, 26):
        raise ValueError("tag-1 skip / tag-6 direct-copy control failed")
    print("131 direct-copy ranges exclude the field; 102 tag-1 bodies skipped; "
          f"zero terminator at file offset {end:#x}")


def replay(image, executable):
    command = ghidra_command(executable)
    script = Path(__file__).resolve().parent / "ghidra/CheckStorageInitializer.java"
    with tempfile.TemporaryDirectory(prefix="openm74-initializer-") as temp:
        run = subprocess.run([
            str(command), temp, "scratch", "-import", str(image.resolve()), "-readOnly",
            "-noanalysis", "-loader", "BinaryLoader", "-loader-baseAddr", "0xc00000",
            "-processor", "C166:LE:16:default", "-cspec", "tasking",
            "-scriptPath", str(script.parent), "-postScript", script.name,
        ], capture_output=True, text=True, timeout=180)
    output = run.stdout + run.stderr
    cases = re.findall(r"INITIALIZER_CASE=([0-9a-z,]+)", output)
    fills = re.findall(r"FILL_RESULT=([0-9,]+)", output)
    restores = re.findall(r"RESTORE_RESULT=([a-z0-9,]+)", output)
    post_restore = re.findall(r"POST_RESULT=([0-9a-f,]+)", output)
    later = re.findall(r"LATER_RESULT=([0-9a-f,]+)", output)
    predicates = re.findall(r"INIT_PREDICATE=([0-9,]+)", output)
    guards = re.findall(r"GUARD_RESULT=([a-z0-9,]+)", output)
    writes = re.findall(r"FIELD_WRITE=([0-9a-f,]+)", output)
    status_results = re.findall(r"STATUS_RESULT=([0-9a-f,]+)", output)
    stock_restore, empty_restore = "stock,165,0,0,0", "empty,165,165,165,165"
    stock_post, empty_post = "0,0,0,c038d2", "165,0,0,c038d2"
    stock_later = "c038d2,c45154,35,0,0,0"
    event_results = re.findall(r"EVENT_RESULT=([a-f0-9,=/]+)", output)
    callers = re.findall(r"CALLER_RESULT=([0-9a-f,]+)", output)
    expected_status = []
    status_cases = []
    for callbacks in (False, True):
        for bit, reads in ((0, 66), (1, 129)):
            clear, set_count = (0, reads) if bit else (reads, 0)
            success_calls, error_calls = (clear, set_count) if callbacks else (0, 0)
            expected_status.append(f"{bit},{int(callbacks)},{reads},{clear},{set_count},"
                                   f"3,c45d70,0,0,0,1,{success_calls},{error_calls}")
            status_cases.append(dict(bit=bit, callbacks=callbacks, status_reads=reads,
                                     success_calls=success_calls, error_calls=error_calls))
    if (run.returncode or "ERROR" in output or "uninitialized" in output.lower()
            or callers != ["0,1,c0c22a", "1,3,c0c226"]
            or event_results != ["0,0,2,1,c45d70,0,0,0,", "1,0,2,1,c45d70,0,0,0,",
                                 "0,1,3,0,c03dc4,0,0,0,c44a4e=0",
                                 "1,1,2,2,c03dc4,0,0,0,c44a9a=2"]
            or status_results != expected_status
            or cases != ["0,102,131,1809,false", "1,1,1,1,false", "2,1,1,1,true"]
            or fills != ["25,4,1,12953"]
            or post_restore != [stock_post, empty_post, empty_post] + [stock_post] * 3
            or later != [stock_later, "c038d2,c03f44,0,0,1,0",
                         "c038d6,c03f44,0,0,1,0"] + [stock_later] * 3
            or predicates != ["0,85,0", "165,0,0", "165,0,0"] + ["0,85,0"] * 3
            or guards != ["0,0,true", "0,1,true", "85,0,false", "85,1,true"]
            or writes != ["c03f40,e023e3,1,0"] * 5
            or restores != [stock_restore, empty_restore, empty_restore] + [stock_restore] * 3
            or re.findall(r"IMAGE_SHA256=([0-9a-f]{64})", output) != [IMAGE_SHA256]):
        errors = [line for line in output.splitlines() if "ERROR" in line]
        raise ValueError(f"initializer replay failed: {cases} {fills} {restores} "
                         f"{post_restore} {later} {predicates} {guards} {writes} {status_results} "
                         f"{event_results} {callers} {errors[:4]}")

    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    decoders = list((command.parent.parent / "Ghidra").rglob("c166.sla"))
    if len(decoders) != 1:
        raise ValueError("expected a single installed c166.sla")
    return dict(
        scope="Both initializer tables from 0xC0221A to the return at 0xC02372, with DPP "
              "register mirroring and two first-table controls. Separate RAM fixture executes "
              "four connected application restore calls from 0xC03266 to 0xC0327E with "
              "stock or empty emulated storage and held-ready reads. Continued startup with "
              "watchdog service omitted, SFR bits backed by private RAM. 35 verified ROM-sum "
              "loops fold their leading bytes, then execute the final iteration. Empty-storage "
              "runs stop at the first field write. Stock runs hold status bit 11 low/high "
              "until the common-status wait repeats, with no completion interrupts. Two "
              "controls set callback pointers from an isolated registration replay at the "
              "status decision. Then supply conditional event delivery and private media "
              "effects, preserve the foreground call context, and let the application set "
              "common status. Separate caller-prefix fixture. No ECU I/O.",
        image_sha256=IMAGE_SHA256, script_sha256=digest(script),
        parent_script_sha256=digest(script.with_name("CheckResetPreparation.java")),
        recovery_script_sha256=digest(script.with_name("CheckStorageRecovery.java")),
        sequence_script_sha256=digest(script.with_name("CheckStorageSequence.java")),
        groups_script_sha256=digest(script.with_name("CheckStorageOtherGroups.java")),
        shim_sha256=digest(script.with_name("EmulateCanLoader.java")),
        located_decoder_sla_sha256=digest(decoders[0]),
        stock=dict(skipped=102, direct_copies=131, byte_stores=1809, field_written=False),
        fill=dict(tag5=25, tag6=4, tag7=1, byte_stores=12953, field_written=False),
        restore=dict(entry_field=165, stock_after_calls=[165, 0, 0, 0],
                     empty_after_calls=[165, 165, 165, 165]),
        post_restore=dict(entry_pc="0xC0327E", guard_marker="0xE02409", guard_bit="0xFD72.0",
                          store_pc="0xC03F40", store_address="0xE023E3", store_value=0,
                          guard_controls=4, stock_marker=85, stock_bit=0, stock_field_reads=0,
                          stock_field_writes=0, status_test="0xC45154", status="0xFFFF0A.11",
                          stock_stop="0xC45D70",
                          empty_marker=0, empty_bit=0, empty_field_reads=0, empty_field_writes=1,
                          empty_stop="0xC03F44", empty_sfr_branch_controls=["0xC038D2", "0xC038D6"],
                          same_byte_copy_control=dict(reads=1, writes=1)),
        status_wait=dict(cases=status_cases, status_address="0xC4E2", common_status=1,
                         branch_pc="0xC45D7A", backedge="0xC45D70", iterations_observed=3,
                         field_reads=0, field_writes=0),
        completion=dict(vector="0xC021B0", wrapper="0xC4559A", worker="0xC4554A",
                        event_bit="0xFFFF04.15", software_delivery=True, active_slot=7,
                        registered_bit_clear=dict(events=3, store_pc="0xC44A4E", status=0),
                        registered_bit_set=dict(events=2, store_pc="0xC44A9A", status=2),
                        unset_callbacks=dict(events=2, common_stores=0, status=1),
                        foreground_return="0xC03DC4", field_reads=0, field_writes=0),
        caller_control=dict(return_site="0xC02456", status_address="0x2001C4",
                            condition_bit=8, load_pc="0xC0C222", field_reads=0, field_writes=0),
        controls=dict(copy_to_neighbor_field_written=False, copy_to_field_written=True),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--ghidra", type=Path, help="replay both tables and restores")
    parser.add_argument("--report", type=Path, help="write JSON evidence from --ghidra")
    args = parser.parse_args()
    if args.report and (not args.ghidra or args.report.resolve() == args.image.resolve()
                        or (args.report.exists() and args.image.exists()
                            and args.report.samefile(args.image))):
        parser.error("--report requires --ghidra and a path distinct from the input image")
    try:
        check_image(args.image.read_bytes())
        if args.ghidra:
            evidence = replay(args.image, args.ghidra)
            if args.report:
                args.report.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
            print("PASS initialization, restore, status callbacks and caller boundary")
    except (OSError, ValueError, struct.error, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f"storage field check failed: {exc}\n")
