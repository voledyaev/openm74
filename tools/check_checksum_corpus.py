#!/usr/bin/env python3
"""Run the ROM checksum and the P0601 monitor mask over a corpus of factory images.

BUILD-TIME tool -- not part of the flasher.  The numbers the README gives for the checksum
("routine found in 119 of 120", "equals AvtoVAZ's published checksum in 105 of the 109 it
lists", "11 factory versions ship with P0601 masked off") come from this run. The corpus
is not in this repository: 120 firmware files are not ours to redistribute.  Point it
at a directory of .bin files, with an inventory.csv beside them that carries the published
checksum per file. Without a configured corpus the check is skipped. Use --survey
to measure a different collection without comparing its totals to the reference.

    python tools/check_checksum_corpus.py DIR
    OPENM74_CORPUS=DIR python tools/check_checksum_corpus.py

Exit status is nonzero when a result contradicts the claims above, so the README cannot
drift from the measurement without this saying so.
"""
import argparse, csv, glob, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "src"))
from openm74 import checksum as C

DEFAULT = os.environ.get("OPENM74_CORPUS", "")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", nargs="?", default=DEFAULT)
    parser.add_argument("--survey", action="store_true", help="measure a non-reference corpus")
    parser.add_argument("--lookup-word", type=lambda s: int(s, 16), metavar="HEX",
                        help="find a stored or computed 16-bit word in covered images")
    args = parser.parse_args()
    if args.lookup_word is not None and not 0 <= args.lookup_word <= 0xffff:
        parser.error("--lookup-word must fit in 16 bits")
    root = args.directory
    if not root:
        print("no corpus configured -- skipped (pass DIR or set OPENM74_CORPUS)")
        return 0
    files = sorted(glob.glob(os.path.join(root, "*.bin")))
    if not files:
        parser.exit(1, "no .bin files in the requested corpus: %s\n" % root)
    official = {}
    inv = os.path.join(root, "inventory.csv")
    if os.path.exists(inv):
        with open(inv, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if row.get("official_cs"):
                    official[row["file"]] = int(row["official_cs"], 16)

    found = field_ok = off_n = off_eq = 0
    truncated = []
    computed = {}
    stored_matches = []
    stale = {True: [], False: [], None: []}
    for path in files:
        name = os.path.basename(path)
        with open(path, "rb") as f:
            data = f.read()
        p = C.find_params(data)
        if p is None:
            print("  no production routine identified   %s" % name)
            continue
        found += 1
        if len(data) < p.covered_end:
            truncated.append(name)
            print("  truncated    %s: checksum needs %d bytes, file has %d"
                  % (name, p.covered_end, len(data)))
            continue
        lo, hi = C.calc(data, p)
        computed.setdefault(bytes([lo, hi]), []).append(name)
        if (args.lookup_word is not None
                and int.from_bytes(C.stored(data, p)[:2], "little") == args.lookup_word):
            stored_matches.append(name)
        if name in official:
            off_n += 1
            if official[name] == (hi << 8 | lo):
                off_eq += 1
            else:
                print("  != official  %s  table %04X, computed %04X, field %s"
                      % (name, official[name], hi << 8 | lo, C.stored(data, p).hex()))
        if C.verify(data, p):
            field_ok += 1
        else:
            stale[C.p0601_monitor(data)].append((name, C.stored(data, p)[:2]))

    print()
    print("images                      %d" % len(files))
    print("checksum routine found      %d" % found)
    print("computed = published table  %d of %d listed" % (off_eq, off_n))
    print("computed = image's field    %d of %d" % (field_ok, found - len(truncated)))
    for k, what in ((False, "masked "), (True, "enabled"), (None, "unknown")):
        print("field stale, P0601 %s  %d  %s"
              % (what, len(stale[k]), " ".join(n for n, _ in stale[k])))
    # Where a stale field came from: the computed checksum of another version, or nothing
    # in the corpus.  "Left over from the version it derives from" holds only for the first.
    borrowed = [(n, computed[f]) for n, f in stale[False] if f in computed]
    for n, src in borrowed:
        print("  %s carries the checksum of %s" % (n, ", ".join(src)))
    print("masked + stale, field is another version's checksum: %d of %d"
          % (len(borrowed), len(stale[False])))

    if args.lookup_word is not None:
        matches = computed.get(args.lookup_word.to_bytes(2, "little"), [])
        print(f"production stored {args.lookup_word:04X}: {', '.join(stored_matches) or 'none'}")
        print(f"production computed {args.lookup_word:04X}: {', '.join(matches) or 'none'}")

    # The README's claims, checked against what was just measured.
    if not args.survey:
        claims = [("all discovered routines have their covered bytes", not truncated),
                  ("routine found in 119 of 120", (len(files), found) == (120, 119)),
                  ("published checksum matched in 105 of 109", (off_eq, off_n) == (105, 109)),
                  ("11 stale fields with P0601 masked off", len(stale[False]) == 11),
                  ("7 of them carry another version's checksum", len(borrowed) == 7),
                  ("2 stale fields with P0601 enabled", len(stale[True]) == 2),
                  ("no stale field with an unreadable mask", not stale[None])]
        bad = [c for c, ok in claims if not ok]
        for c, ok in claims:
            print(("  OK   " if ok else "  FAIL ") + c)
        if bad:
            print("README claims no longer match the corpus: " + "; ".join(bad))
            return 1
        print("ALL README CHECKSUM CLAIMS HOLD ON THE CORPUS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
