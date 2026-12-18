"""Check the incremental byte-sum dispatch in the stock preproduction I414DA01."""

import argparse
import hashlib
import json
import struct
import subprocess
import tempfile
from pathlib import Path

from check_can_loader_emulation import ghidra_command

SHA256 = "dcbe56fe371c777fb6523274244d5a3bb5badddaf471cde6fab28d13dbfe90ce"
BASE = 0xC00000


def check(image: bytes) -> None:
    def expect(offset: int, signature: str) -> None:
        pattern = bytes.fromhex(signature)
        if image[offset:offset + len(pattern)] != pattern:
            raise ValueError(f"instruction mismatch at {BASE + offset:#08x}")

    # These operands and conditions were decoded independently with Ghidra C166.
    expect(0x29C6E, "d7408003 c2fb040c 46fb2200 eae088a2 5c1b d4bb2066 9c0b")
    expect(0x515B4, "e6012003")  # DPP1 maps logical 0x6620 to 0xC82620.
    # An aligned absolute branch/call operand to this entry must contain 0x9c6e.
    expect(0x29C6C, "db00")  # RETS also precludes ordinary linear fall-through.
    if 0x9c6e in (word for word, in struct.iter_unpack("<H", image)):
        raise ValueError("new aligned absolute entry operand")
    # Check the signed byte reach of CALLR/JMPR and four-byte bit branches.
    entry = 0x29c6e
    for at in range(entry - 258, entry + 256, 2):
        opcode = image[at]
        if opcode == 0xbb or opcode & 0xf == 0xd:
            length, displacement = 2, image[at + 1]
        elif opcode in (0x8a, 0x9a, 0xaa, 0xba):
            length, displacement = 4, image[at + 2]
        else:
            continue
        signed = displacement if displacement < 128 else displacement - 256
        if at + length + 2 * signed == entry:
            raise ValueError(f"possible relative entry branch at {BASE + at:#08x}")
    cursor = 0x29C86
    for state, target in enumerate(struct.unpack_from("<35H", image, 0x82620)):
        if target != (cursor & 0xFFFF):
            raise ValueError(f"unexpected jump-table target in state {state}")
        expect(cursor, "f2fb34c2 66fbff3f 46fbff3f")
        if state == 34:
            expect(cursor + 12, "ed0e")
            break
        # ULE branches to the common add. The alternative encodes the next page.
        page = 0x301 + state
        state_load = (f"e1{(state + 1) * 16 + 9:02x}" if state < 15
                      else f"e7f9{state + 1:02x}00")
        signature = (f"eaf04ea2 e00b e6fc{page.to_bytes(2, 'little').hex()} "
                     f"f6fb34c2 f6fc36c2 {state_load} d7408003 f7f9040c db00")
        expect(cursor + 12, signature)
        cursor += 12 + len(bytes.fromhex(signature))
    expect(0x2A24E, "f2fb34c2 f2fc36c2 dc4c a99b c09b d7400200 04fb2c3c 248f34c2 db00")
    aliases = {0x3c2c, 0x7c2c, 0xbc2c, 0xfc2c}
    operands = [2 * i for i, (word,) in enumerate(struct.iter_unpack("<H", image[:0x80000]))
                if word in aliases]
    if operands != [0x16e6c, 0x2a262, 0x2a27e]:
        raise ValueError("unexpected aligned accumulator operand")
    # Search every alignment for the production word-plus-inverse representation
    # of one observed page or of all pages named by the switch, using file bytes.
    for end, expected in ((0x4000, 0x16c0), (35 * 0x4000, 0x1af9)):
        value = sum(image[:end]) & 0xffff
        if value != expected or struct.pack("<HH", value, value ^ 0xffff) in image:
            raise ValueError(f"stored-field comparison differs for range ending at {end:#x}")
    reset = "e00b e6fc0003 f6fb34c2 f6fc36c2 d7400200 f68e2c3c d7408003 f78e040c"
    expect(0x16E58, reset)
    expect(0x2A26A, reset)


def replay(image: Path, executable: Path) -> dict:
    script = Path(__file__).resolve().parent / "ghidra/CheckPreproductionSum.java"
    command = ghidra_command(executable)
    with tempfile.TemporaryDirectory(prefix="openm74-preproduction-sum-") as temp:
        run = subprocess.run([
            str(command), temp, "sum", "-import", str(image.resolve()),
            "-readOnly", "-noanalysis", "-loader", "BinaryLoader", "-loader-baseAddr",
            "0xc00000", "-processor", "C166:LE:16:default", "-cspec", "tasking",
            "-scriptPath", str(script.parent), "-postScript", script.name,
        ], capture_output=True, text=True, timeout=300)
    output = run.stdout + run.stderr
    marker = "PREPRODUCTION_SUM_PASS active=210 inactive=221 independent_page=1 consecutive=65538"
    if (run.returncode or "ERROR" in output or "uninitialized" in output.lower()
            or marker not in output):
        raise ValueError(f"preproduction sum replay failed:\n{output[-3000:]}")
    print(marker)
    decoders = list((command.parent.parent / "Ghidra").rglob("c166.sla"))
    if len(decoders) != 1:
        raise ValueError("expected one installed c166.sla")

    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    return dict(scope="Stock initializer fragment and individually invoked dispatch in private "
                      "emulated memory. All state-byte values and a full offset cycle. "
                      "No hardware scheduling or external state changes.",
                image_sha256=SHA256, script_sha256=digest(script),
                parent_script_sha256=digest(script.with_name("CheckResetPreparation.java")),
                shim_sha256=digest(script.with_name("EmulateCanLoader.java")),
                located_decoder_sla_sha256=digest(decoders[0]), result=marker)



if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--ghidra", type=Path, help="replay the sum in analyzeHeadless")
    parser.add_argument("--report", type=Path, help="write JSON evidence from --ghidra")
    args = parser.parse_args()
    if args.report and not args.ghidra:
        parser.error("--report requires --ghidra")
    data = args.image.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA256:
        parser.exit(1, "expected the stock I414DA01 image\n")
    check(data)
    print("35 dispatch targets verified; consumer of incremental accumulator 0x00bc2c unknown")
    if args.ghidra:
        result = replay(args.image, args.ghidra)
        if args.report:
            args.report.write_text(json.dumps(result, indent=2) + "\n")
