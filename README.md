# OpenM74

[![Tests](https://github.com/voledyaev/openm74/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/voledyaev/openm74/actions/workflows/tests.yml?query=branch%3Amain)

[Download the latest release](https://github.com/voledyaev/openm74/releases/latest) · [Bench wiring](docs/HARDWARE.md) · [Русский](README.ru.md)

Read and write the internal flash of an **Itelma M74 CAN** engine ECU (Infineon XC2765X)
over K-line, on the bench. Cross-platform, no vendor DLLs, no dongle, MIT licensed.

![The main window on Windows](docs/img/screenshot-main-en.png)

The screenshots show the released v1.0.1 interface. The current source uses a workspace: choose
Read or Write, then start with the action button; the log opens in a separate window.

### Start here

| Job | First action | What to check |
|---|---|---|
| Compare files without an ECU | Compare files… | Check lengths and differences. The ROM checksum is a separate check |
| Capture a copy | Read | Check the board and connections against the [guide](docs/HARDWARE.md). Confirm that a full dump was saved |
| Prepare a write | Write | A full 832 KiB image is required. Review the file, ECU, port, verification mode and backup folder before confirming |
| Review an interruption | Open **Job history…** and locate the original backup | Check whether writing began. Confirm the target and image again before selecting resume |

[Product scope and delivery plan](docs/PRODUCT.md) separates current features from proposed work.

### Working with files

**File review without an adapter.** Start `uv run openm74-gui --offline` from the
repository. Optionally add a folder containing read or write records after `--offline`.
This mode skips port discovery and disables ECU communication. Inspect an image,
compare two files, or use **Job history… → Check files** to verify the intended
image and original backup against the recorded hashes. Normal operation requires
a separate launch. A [training kit](docs/PRODUCT.md#handing-off-an-interrupted-job)
is available for an interruption exercise.

In **Write**, selecting a full image checks its ROM checksum on the computer. The form and
confirmation show whether it matches, differs or could not be checked. A mismatch is advisory.
Before asking for a power cycle, the workspace checks the destination folder and free space.
Blocking conditions are listed separately from warnings. Review the file SHA-256 and the
backup location in the confirmation. Changing the image or write settings invalidates approval.
The engine uses the reviewed bytes even if the file is replaced later.

**Read the outcome before disconnecting.** A partial file is an incomplete capture.
A complete read without a reference leaves the comparison open. A write refused before
erasing and an interrupted write have separate outcomes. Fast mode checks sector
checksums. Reliable mode also requires a final byte comparison. Check the counts of
skipped sectors and unplaced bytes. Leave the original backup intact and review the
target and image before choosing resume for another attempt.

**After reading**, open **Job history… → Check capture**. For a standard read
the GUI saves an `openm74-read-<uuid>.json` record in the working folder.
It contains paths, size, SHA-256 and the result of any reference comparison.
The check verifies the saved file against its record offline. A matching
prefix says nothing about the remaining bytes. A short file cannot serve
as a full recovery backup. Opening the comparator compares complete files.
Use the text report to share the result without local paths. On the CLI,
opt in with `--oneshot --read-record-dir DIR` and choose an existing directory.
A record error is reported separately and leaves the read outcome unchanged.

**After an interruption** open **Job history…** and select the record by time and
image hash. Each standard full-image write with a backup has a local
`openm74-job-<uuid>.json` beside its first backup. Keep the files and their original
names. A later snapshot can contain a partly programmed image. A record with no final
outcome may belong to an active job. Check that it has stopped first.

* **Compare backup and image** compares the original backup and intended file on disk.
  It cannot establish the current contents of the ECU.
* **Prepare to resume** checks the files and fills in the form. It starts no I/O on the
  ECU. Confirm the same physical unit for this attempt. Before erasing, the engine
  compares identification data, flash layout and the preserved boot sector. Those
  measurements can match across units. A lost or changed backup blocks continuation.
* **Export report…** creates a new UTF-8 `.txt` with hashes, attempts, verification
  and exceptions. Share that file instead of the local record, which contains paths.
  A failed export leaves the job outcome intact.

For a final machine-readable outcome add `--progress json --job-summary` to a standard
read or write. The [event fields](docs/DEVELOPING.md) can include local paths.
After a read, the workspace shows the path to the saved image or partial capture. After a write
attempt, it shows the saved backup. The folder button opens the file’s location.
**Compare files…** shows the full SHA-256 of the selected image or saved readout.
Each 768 or 832 KiB image also has its own internal ROM checksum result. Two identical
copies can both have a checksum mismatch.
Clicking **Compare files…** while its window is open brings it forward with the current pair.
If you select another image in the workspace first, the button compares it with the same second file.
Choose a second local file to compare their contents, or copy either hash. The window
identifies paths that point to the same file, including links. Empty files trigger a warning and have
no digest to copy. For separate nonempty files of equal
size it shows how many bytes differ and the first differing file offset. For unequal sizes
it shows both lengths, whether the shorter file matches the start of the longer file, and where
the longer file’s extra bytes begin. When the shared portion differs, the window gives the count
and first differing offset within it. If a file changes after comparison, the window clears the result.
For the first difference, two hex rows show the same file offsets with up to four bytes on
each side. Brackets mark the differing position. A dash pair (`--`) marks a missing byte
at the end of the shorter file.
Use **Previous** and **Next** to select a difference range. The counter shows its position, inclusive
bounds and length. Enter a range number (starting at 1) or a file offset such as `0x1A` or `@0x1A`, then press
**Enter** or **Go**. An offset selects the range containing that byte. If the byte matches or
the offset is outside both files, the current range stays selected. Moving to another range
reads at most nine bytes per file. Large range indexes
use temporary disk space released when the comparison changes or closes.
Use **Copy @0x… for map search** to copy the start of the selected range, then paste
it into the map search field in your calibration editor. If one file is an exact prefix, the address points
to the first extra byte in the longer file.
The window counts uninterrupted ranges of differences and lists the first three with inclusive
start and end offsets and lengths in bytes. Extra bytes at the end of a longer file count as
one range, joined to the previous range if they touch.
**Copy range** copies the selected inclusive bounds as `@0x1A-0x2F` for map search.
Paste the same format into the jump field to select the range containing both offsets.
**Export all ranges to CSV…** saves every range for the reviewed pair, including any extra
bytes at the end. The CSV columns are hexadecimal start, inclusive hexadecimal end, and
decimal byte length. Export rereads both files and checks their SHA-256 before replacing
the chosen CSV. Choose a separate regular file.
Use **Check again** to compare the same paths. If a selected file could not be read, the
window retries automatically when that file appears or changes.


---

## What it does

* **Reads** the full 832 KB image in a single pass to a `.bin` file
* **Writes** a full `.bin` image back, verifying every sector as it goes
* Writes the image as opaque bytes — it never edits calibrations or rewrites a byte it
  was given
* **Reports the ROM checksum** of any image: on read, so a dump that is not
  self-consistent is visible; before a write, so an image that would raise `P0601`
  is flagged. To do that it reads the image's own machine code, and only to do that.
  It warns, it does not block or recompute — openm74 writes the bytes it is given

Both directions have been proven byte-exact on hardware: an image written by this tool
and then read back by a *different* mechanism matched the source file 851968/851968.

## What it is not

* Not a calibration editor, not a tuning tool, not a diagnostic scanner
* Not for the external ST 95160 EEPROM — that is a separate chip and wants a clip-on
  programmer, not this connector
* Not for other ECU families as it stands — but "M74" covers at least six different
  microcontrollers, and this one targets the `SAK-XC2765X`. The non-CAN M74 uses the same
  part in the available image inventory. Mikas and Marelli remain candidates without
  inspected samples; see [ECU support evidence](docs/ECU_SUPPORT.md). M74K and the other
  architectures listed below remain outside support. A write is refused unless the silicon
  identifies itself as the part these stages were built for. Reading is never refused, and a
  dump from an unrecognised unit is exactly what would let it be supported —
  [docs/FINDINGS.md](docs/FINDINGS.md) §2b.

## Why it exists

**K-line is the implemented path for full backup and recovery.** The mask-ROM UART BSL
and the flash-resident CAN loader are separate mechanisms. Earlier CAN/ROM experiments
must not be treated as tests of the resident loader's startup protocol.

Offline analysis identifies erase, program and CRC paths in the examined resident loader,
with a restricted address range. There is no identified bulk-upload command. A hypothesis
for reconstructing four-byte regions from CRC replies passes local mathematical checks,
but no such exchange has been tested on an ECU, and it cannot provide a full recovery
backup. CAN read/write remains research, not a supported feature; see
[the loader analysis](docs/CAN_LOADER.md).

K-line is the alternative, and the microcontroller's own mask-ROM serial loader takes
arbitrary code and runs it — which is what makes reading possible at all, and what makes an
erased ECU recoverable rather than scrap.

What this project adds over the existing K-line tooling is **cross-platform**, **verified**
and **quick**: it runs on Windows, macOS and Linux from one code path; it checks a full
backup before erasing by default, verifies each programmed sector and reports any mismatch, and a whole 832 KB image goes in about eight minutes in fast mode, about thirteen in the reliable one that is the default.

CAN research is paused at an offline checkpoint (2026-10-27), pending ECU/adapter bench
validation. [Research index and restart guide](docs/RESEARCH.md) collects the evidence,
reproduction commands and unresolved questions. The working application remains K-line only.

## Safety

Flashing an ECU can leave it non-running. This tool is built around that fact:

* **In the GUI and by default in the CLI, both write modes require a full backup before erasure.**
  The backup is checked against the ECU's own checksum. The CLI has an explicit exception,
  `--no-backup`, which omits this recovery copy. (`--write-selftest`, which rewrites a single page or sector, saves that page or
  sector instead of all 832 KB — same rule, proportionate scope.)
* **Every sector is verified** after it is written; a mismatch stops the run rather than
  being discovered at the end
* **A write can be stopped, and resumed.** Closing the window during one asks the write to
  finish the sector it is on and stop there — behind it everything is verified, ahead of it
  nothing has been touched. `Ctrl-C` on the command line does the same. Resuming via
  `--continue-job` checks the sectors again and skips those that match.
  The first stop request takes effect before the next erase. A running
  `--write-selftest` finishes restoring its original bytes once its first erase has begun.
  A request after the last sector lets final verification finish. A second `Ctrl-C`
  interrupts immediately and can leave the current sector incomplete.
* **The boot loader lives in mask ROM** and does not depend on flash contents, so an ECU
  whose flash is empty or half-written should still answer this same tool. Said as
  reasoning, not as a demonstration: recovery from a deliberately erased ECU has not been
  tested here, and it needs the same things a first write needs — the transceiver fitted,
  program-enable asserted, and a power cycle you can actually perform.

It will still refuse to claim success it has not earned: if part of the image could not
be placed, it says so instead of printing a green line.

## Hardware you need

* An M74 CAN ECU with the **L9637D K-line transceiver populated**. On the unit this was
  built against the footprint was empty and the part had to be fitted; there is evidence
  that other production runs ship with it already there, so **look at your own board
  first**. See [docs/HARDWARE.md](docs/HARDWARE.md), which covers the
  modification, the pull-up value that matters, and the pinout.
* Any K-line capable USB adapter (a K+DCAN cable works)
* A 12 V bench supply

The wiring is also in the program, so it is in front of you while you are wiring rather
than in a browser tab you have to keep finding — Help → Wiring:

![The wiring page of the built-in help](docs/img/screenshot-wiring-en.png)

## Quick start

Ready-made downloads are on the [Releases](https://github.com/voledyaev/openm74/releases) page, with the SHA256 of each
file next to it. They are not kept in the tree: a committed binary is ten megabytes added to
history on every rebuild, for a file that goes stale the moment the source moves — and a
stale binary beside fresh sources is worse than none, because whoever downloads it gets bugs
that were already fixed.

**Windows, no install at all:** download `openm74.exe` and run it. Nothing else is needed —
no Python, no runtime, no administrator rights.

**macOS, no install either:** download `openm74-macos-arm64.zip`, unzip, and run
`openm74.app`. Apple Silicon, macOS 11 or newer. The first launch needs **right-click →
Open**: the app is not notarised, so Gatekeeper's normal double-click path refuses it and
says the developer cannot be verified. That is expected, not a broken download — and it is
asked once, not every time. An Intel Mac needs its own build on an Intel Mac.

**From source** ([uv](https://docs.astral.sh/uv/), one command sets everything up):

```
uv sync
uv run openm74-gui                                          # graphical
uv run openm74 --port COM3 --oneshot --out dump.bin          # read
uv run openm74 --port COM3 --flash image.bin --yes           # write
uv run openm74 --port COM3 --linktest                        # check the wiring
```

For a backed-up full write, select the exact record with `--continue-job PATH` and
confirm the physical unit with `--confirm-same-ecu` in addition to `--yes`.
The default `--backup-dir` is the working directory. Legacy `--resume` for a full
write works only if that directory has no job records and cannot check the original
target or backup.

For the read command above, a short capture goes beside the chosen output as
`dump.bin.part`. If synchronization fails, the raw capture goes to `--backup-dir`
as `dump.bin.raw`. Retries keep earlier captures and report the actual filename.
A complete read replaces the chosen dump only after the new data has been saved.
For complete dumps, `--oneshot`, `--mon-read` and `--stitch` follow output symlinks,
require a regular file as the destination and preserve an existing file's Unix rwx bits.

Plain pip works too: `pip install -e .`, then `openm74` and `openm74-gui`.

The application keeps its files **beside itself** — log, settings and pre-flight backups all
land in the folder the executable is in, so a copy of that folder is the whole installation
and there is one place to look. On macOS that means next to `openm74.app`, never inside the
bundle: writing in there would invalidate the signature and the app would stop launching.

It falls back to your home directory when that is impossible, and says which it did on the
first line of the log rather than leaving you to guess. Impossible happens for real reasons:
Program Files and /Applications are not writable, and a quarantined bundle opened from Finder
can be *app-translocated* — run from a randomised read-only copy that disappears afterwards,
taking anything written next to it with it. `OPENM74_DIR` overrides the choice.

The GUI is in English or Russian, chosen from the system language and switchable from the
**View menu** — the system menu bar on macOS, an in-window one elsewhere; the choice is remembered. Russian if the system says Russian, English for
everything else — a tool that silently speaks Russian to someone whose machine is set to
Portuguese is one they cannot use at all. `OPENM74_LANG=ru|en` overrides it.

The engine's log stays English on purpose. It is addresses, hex, register names, baud rates
and status bytes, and translating `ACK` or `baud` makes a log harder to search, harder to
compare against these documents and harder to paste into a bug report. What a person needs
to *understand* does not come from that stream anyway: it arrives as structured events
(`--progress json`) and the interface renders those in the chosen language.

The same menu switches the light or dark appearance, which otherwise follows the system.
`OPENM74_THEME=light` (or `dark`) forces one — useful for checking the palette you are not currently sitting in, since the
alternative is changing the whole machine's appearance and restarting, which is slow enough
that in practice nobody does it, and a palette nobody looks at is how a window full of
invisible text ships.

To compare a read against a dump you took earlier, pass `--reference dump.bin` (or set
`OPENM74_REFERENCE`). None is shipped: a dump is one vehicle's data.

Offline, `--verify FILE --reference REF` exits successfully when both files are
nonempty and byte-identical. Without a reference it reports SHA-256 and the ROM
checksum for a nonempty file. The ROM checksum is advisory in both cases.
With `--progress json`, the final `result` has `what="verify"` and reports
`reference_status` when the input could be read. The same line in the text report
shows both outcomes. The JSON field `rom_checksum_status` describes the input
file’s internal checksum: `match`, `mismatch`, or `not_checked`.

For `--oneshot` and `--mon-read`, a successful read can differ from an earlier
dump. The read result reports the comparison separately in `reference_status`.
A limited read compares only its requested range. The GUI also shows whether
the saved image matched or differed, or the selected reference could not be used.
Choose separate files for the dump and the reference.

Bringing up a new bench and nothing works? `--linktest` measures both directions
separately and says which one is bad and what that implicates. There are lower-level
probes too — see [docs/HARDWARE.md](docs/HARDWARE.md).

Every operation begins by asking you to power-cycle the ECU. That is not a quirk of this
tool: the ROM loader only arms on a true power-on reset and measures the line speed from
the very first byte, once. See [docs/PROTOCOL.md](docs/PROTOCOL.md).

**And it cannot be done in software — measured, not assumed.** A stub that stops feeding the
watchdog does reset the MCU (it streamed for 0.21 s and went quiet), but twelve handshakes
over the next 3.6 s got back nothing: after a watchdog reset control goes to the resident CAN
loader, which does not speak K-line. If you want the prompt gone, the supply itself has to be
switched — `--power-line dtr|rts` drives a relay or high-side switch on the +12 V feed
through the adapter's handshake pin and cycles the ECU for you. That path is opt-in and has
not been exercised on hardware here, because this bench has no such switch.

## Two modes

| | `reliable` (default) | `fast` |
|---|---|---|
| Per-sector verify | byte-exact read-back | checksum computed by the ECU |
| Full image read-back at the end | yes | no |
| Blank check after each erase | full sector | first page |
| Whole image, backup included | **~13 minutes** | **~8 minutes** |

Both run at the same line rate, chosen by measurement. The modes differ in exactly one
thing: how hard a written sector is checked afterwards.

### How fast, and what actually limits it

Measured end to end on two different hosts, an M74 CAN ECU and a K+DCAN cable, at the
115200 the tool now settles on:

| | |
|---|---|
| Reading the whole 832 KB | **about 2 minutes** (~6900 B/s sustained) |
| Sector erase | 0.02 s |
| Programming a sector's 32 pages | 1.44 s |
| Verifying a sector by checksum | 0.02 s |
| Verifying a sector by reading it back | 0.59 s |

Per rate, each one exercised the way it is used — a sustained read *and* real page
programming, not a ping:

| Rate | Sustained read | Pages resent |
|---|---|---|
| 38400 | 2415 B/s | 0 |
| 57600 | 3604 B/s | 0 |
| 76800 | 4720 B/s | 0 |
| **115200** | **6973 B/s** | **0** |
| 153600 | the ECU stops answering at any rate afterwards | — |

**What dominates is programming, not erase, and not the wire.** That is worth saying
plainly because this project spent a long time believing the opposite: an earlier version
of these documents put the erase at five seconds and told you a whole image could not go
below seventeen minutes. Both came from runs where the host's own serial driver was
corrupting the link, so every erase overran its timeout and was clocked as recovery. See
[docs/QUIRKS.md](docs/QUIRKS.md) §1.


A pre-flight backup is taken in both. Speed is chosen by measurement, not by the user:
the tool probes the link, picks the fastest rate that sustains *the job it is about to
do*, and steps down if that turns out to be optimistic.

A write therefore begins by reading — the whole image comes out before anything is erased:

![Taking the pre-flight backup](docs/img/screenshot-reading-en.png)

and then goes in a sector at a time, each one erased, programmed and read back before the
next is touched. The counter shows retries as they happen rather than hiding them: on this
link a corrupted frame is normal, and it is resent, which is why the number climbs while
nothing is wrong.

![Writing sector by sector](docs/img/screenshot-writing-en.png)

## Other ECUs you may be able to try

**Untested, entirely at your own risk, and read the sentence after the table before you act
on it.**

The tool targets the Infineon `SAK-XC2765X` reference platform. Reported hardware
associations below are candidates, not proof that another ECU has the same wiring,
firmware protocol or safe flash layout. The [evidence audit](docs/ECU_SUPPORT.md)
records exactly which images and hardware have been inspected.

| ECU | Microcontroller | Map verified here? | How strong is the evidence |
|---|---|---|---|
| **M74** (non-CAN, K-line) | reported SAK-XC2765X | no board measurement | image comparison only |
| **M74 CAN** | SAK-XC2765X | **yes** | this is the reference unit — measured |
| **Mikas 12 / 12.3 / 12.48** | exact variants unverified here | no | no firmware sample or bench test |
| **Marelli IAW 7GV** | reported SAK-XC2785X | no | no firmware sample or bench test |
| **Marelli IAW MIU4** (Vespa, Moto Guzzi, Aprilia) | exact variants unverified here | no | no firmware sample or bench test |
| M74K | ST10F273 | no | different core entirely |
| M74M | XC2361A or XC2060M | XC2361A shares the die; XC2060M unknown | no public datasheet for XC2060M |
| M74.8 and later, M74.9 | SPC58, then ARM | no | different architecture |
| Yanvar 5.1 / 7.2 | SAF-C509 (8-bit) | no | — |
| Yanvar 7.2+ / M73 | ST10F273 | no | — |

**The tool checks this for you, and you should let it.** Before writing it asks the silicon
what it is and where its memory answers from, and refuses if either disagrees. That check is
not about picking the wrong file — it is there because this family contains parts that
answer the same handshake, honestly report the same 832 KB, and put their flash somewhere
else. `--force-unknown-ecu` on the command line, or the **Advanced** menu in the interface,
turns it off; both say what they are overriding.

**Reading is never blocked.** If you have one of the rows above, or something else entirely,
a dump does not erase or program anything — and a dump plus the output of
`tools/probe_identity.py` is exactly what would turn a "maybe" in that table into something
this project can actually support. Reports are welcome.

Two warnings that are not boilerplate. The wiring differs between these ECUs even where the
silicon does not — programming-enable and K-line land on different connector pins, and
[docs/HARDWARE.md](docs/HARDWARE.md) describes only the M74 CAN. And a successful handshake
proves nothing: `0xD5` is answered by every modern C166-family part including ST10, which
loads code to a completely different address.

## ROM checksum

The ECU keeps a 16-bit checksum of its own ROM and, by its code, raises `P0601` when
the image does not add up to it — while the `P0601` monitor is enabled in the image's
monitor mask. On the bench car that took about three minutes after start — observed
once, from an image written with a stale checksum. The dealer and loader tools do not recompute it, so
an edited image flashed by them trips the code — a nuisance that hides real faults
behind it.

openm74 does not edit images, so it never needs to recompute the checksum. What it
does is *report* it: `--verify FILE` and every dump print whether the image is
self-consistent. A full-image `--flash` prints the same before the session starts,
and again after the pre-flight backup if the boot sector it leaves alone makes the
result differ from the file — the sum covers the boot sector, so a self-consistent
image flashed onto an ECU with a different boot sector can end up inconsistent.
Without a backup only the file is checked, and the run says so. A partial `--write` is checked after the backup, on the
ECU's own image with that range laid over it — the file's checksum says nothing
about what a fragment does to the ECU. A mismatch is a warning, not a refusal — it
may be an unfinished file, and recomputing it is the calibration editor's job, not
the flasher's.

A mismatch is not by itself a promise of `P0601`, so the report says what the
image's own monitor mask does with it: enabled, masked off, or not determined.
"Masked off means not reported" is read from the disassembly; no masked image has
been run on hardware.

The algorithm and the monitor mask are read out of each image's own machine code
rather than from a table, because the summed range, the checksum field's position
and whether the reserved sector `0x0F000` is included all vary between software
versions. Measured against 120 factory images (a corpus that is not in this
repository; `tools/check_checksum_corpus.py` re-derives every number here when it is
given one):

| | |
|---|---|
| production checksum routine identified | 119 of 120. The separate routine in pre-production `I414DA01` compares RAM `0xBC2A` with ROM `0xC8BD58`. The stock file stores `0x862B` there and its covered bytes sum to `0x2AF9`. The GUI preview and CLI report this factory discrepancy only for its exact SHA-256. [Research and verification](docs/RESEARCH.md) |
| computed = AvtoVAZ's published checksum | 105 of the 109 the table lists |
| computed = the image's own field | 106 of 119 |
| field stale, `P0601` masked off | 11 — 7 of them carry the checksum of another version in the corpus |
| field stale, `P0601` enabled | 2 — `I465AI01`, `I484DH01`; what the ECU does with them has not been observed |

Of the four misses against the published table, two are single-digit typos in the
table (`I444GS10`, `I484DK05`: the image's own field agrees with the computation).
The other two are the earliest versions, `I414DB02` and `I444CB02`, the only ones
whose routine sums the reserved sector. The table matches them with that sector
as zeros; the factory's own field in both images matches it only as `9b 1e` — what
that sector reads back as on the bench unit — and that is how it is summed here, so
a dump read off a block is reported correctly as-is.

## Status and limitations

Be clear-eyed about what has and has not been demonstrated.

**Proven on hardware:** full read (repeatable to an identical SHA256 across sessions, line
speeds, and both host operating systems — the same ECU has been driven from macOS and from a
separate Windows PC), full write of a *different* image with every sector verified, and the
original written back and read out matching byte for byte — 851968/851968. Both write modes
have now been run start to finish, and `fast` — whose per-sector check is a checksum the ECU
computes — was confirmed afterwards by a full read on a later session that matched the
source image 851968/851968.

**The link adapts itself, and on a bench like this one it has to.** Measured here, the same
cable and connector delivered a clean 19200 in one session and could not carry a backup at
57600 twenty minutes later. So the tool starts at the mode's rate, watches its own transfers
— real pages, real answers, not a synthetic probe — and drops a rung when what it observes
says the run is at risk or that the rung below would deliver more. It never climbs back, and
it never slows down merely because the log looks busy. On a bench that does not need any of
this, none of it fires.

**Limitations you should know about:**

* **One ECU.** Everything here was developed and verified on a single unit. Other board
  revisions and part numbers are untested. If yours behaves differently, the diagnostics
  in [docs/HARDWARE.md](docs/HARDWARE.md) are the place to start, and a report is welcome.
* **Linux has been built and looked at, but not yet driven against an ECU.** Both test
  suites, every platform check, a PyInstaller bundle and the interface itself were run on
  Ubuntu 22.04 (arm64, in a container) and the window was screenshotted in both palettes
  and both languages. What that does *not* cover is the serial layer against real hardware:
  the port naming, the `dialout` group, and the mid-session baud change. The development
  bench is a Mac, and a container on a Mac cannot be given the USB adapter.
* `--oneshot` (the streaming reader) does not use the mid-session speed change, so it
  runs at the handshake rate. Reading through the monitor is faster.
* `reliable` mode has now been run end to end on hardware: a full 832 KB image written with
  205 of its 206 sectors verified byte for byte — the 206th is `0xC0F000`, which has no
  memory behind it on this part and is named and skipped — zero retries across the run, followed by
  a full read-back. The image was then read out again by the *streaming* reader — a
  different mechanism from the monitor that wrote it — and matched.
* Writing is limited by page programming, which scales with the line rate — a sector erase
  is 20 ms and is not the bottleneck. A whole image runs about 8 minutes in fast mode and
  13 in reliable, backup included.

## Disclaimer

This project exists for **research, education, repair and recovery**. It was built to
understand a microcontroller's documented bootloader and to make backing up and restoring
an ECU's flash something you can do yourself, verifiably, without a dongle.

**What it is not, deliberately:**

* It does not bypass, defeat or circumvent any protection mechanism. It uses the MCU
  manufacturer's own serial loader, which is a documented feature of the part and is not
  key-protected, password-protected or encrypted. Nothing here defeats a security measure
  because there is no security measure in the path. This part *does* have a flash
  protection facility, and the tool's relationship with it is to **read it and report it**:
  it checks the protection registers before writing and stops at any sector protection
  refuses. Disabling that protection needs a 64-bit password command sequence, which this
  tool does not implement and will not.
* It contains no third-party code. The stages and the host were written from the
  manufacturer's documentation and from measurements taken on hardware.
* It does not read, modify or interpret the *content* of a firmware image. It moves bytes
  in and out. It is not a calibration editor and has no notion of what any byte means.
* **It never touches the network.** No telemetry, no update check, no phoning home — there
  is no code in it that opens a socket. It works on a bench with no internet at all, and
  that claim is checkable by reading one file with one dependency rather than taken on
  trust. For a tool you are asked to point at someone else's ECU, that should be stated
  rather than assumed.

**Your responsibility.** Flashing an ECU can leave a vehicle inoperable, and modifying
engine control software may be restricted where you live — emissions and roadworthiness
rules are the usual ones, and they vary by country. Use this on hardware you own or are
authorised to work on, and make sure what you do with it is lawful where you are. That
judgement is yours, not this project's.

**No warranty.** The MIT licence says this in legal language; in plain language: this
software is provided as-is, and the authors are not liable if something goes wrong. Keep
the original backup separate from any copies taken after an interruption.

## Documentation

* [docs/HARDWARE.md](docs/HARDWARE.md) — the ECU modification, pinout, bench wiring
* [docs/PROTOCOL.md](docs/PROTOCOL.md) — bootloader entry, stages, the monitor's command
  set, flash command sequences
* [docs/ECU_SUPPORT.md](docs/ECU_SUPPORT.md) — support evidence and offline research coverage
* [docs/CAN_BENCH_PLAN.md](docs/CAN_BENCH_PLAN.md) — planned CAN entry, read, freshness and recovery experiments
* [docs/CAN_CLIENT.md](docs/CAN_CLIENT.md) — experimental offline client contract and reply matching
* [docs/CAN_LOADER.md](docs/CAN_LOADER.md) — static map of the flash-resident CAN loader;
  entry conditions, register-derived identifiers and unverified runtime assumptions
* [docs/QUIRKS.md](docs/QUIRKS.md) — everything the K-line does that no datasheet mentions
* [docs/FINDINGS.md](docs/FINDINGS.md) — the error model, dead ends, and the measurement
  mistakes that produced them
* [docs/DEVELOPING.md](docs/DEVELOPING.md) — the JSON interface, building, running the checks

**If you are building anything that talks to hardware over a serial port, read
[QUIRKS.md](docs/QUIRKS.md) §1 even if you never touch an ECU.** The largest apparent
physical-layer effects on this link — a corrupted byte at every turnaround, failure rates
that tracked the shape of the data, an erase that seemed to take five seconds — were the
host reprogramming its own serial port mid-transfer. Every one of them was reproducible and
had a coherent bit-level explanation, and every one of them was wrong.

