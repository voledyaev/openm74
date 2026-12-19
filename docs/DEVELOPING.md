# Developing openm74

Everything a contributor needs and a user does not: the machine-readable interface, how to
build the application, and what to run before committing. For using the tool, see the
[README](../README.md).

Every page in `docs/` has a Russian counterpart alongside it (`*.ru.md`). **The English is
the source of truth**: when the two disagree, the English is right and the Russian is a bug.
That is not a preference, it is the only arrangement under which a translation cannot quietly
become a second, wrong set of measurements — and `tools/check_docs_parity.py` enforces the
part a machine can check.

---

## Driving it from another program

`--progress json` splits the two audiences that were previously sharing one stream:

```
stdout   exactly one JSON object per line, nothing else, ever
stderr   the human log, unchanged and still worth reading
```

```
uv run openm74 --port COM3 --progress json --flash image.bin --yes
{"baud": 9600, "event": "stage", "ok": true, "stage": "handshake"}
{"addr": 12591104, "baud": 115200, "bytes": 843776, "estimate": 422, "event": "stage", "resume": false, "sectors": 206, "stage": "writing"}
{"addr": 12591104, "done": 1, "eta": 28, "event": "progress", "op": "write", "retries": 0, "skipped": false, "total": 206, "unit": "sectors"}
{"addr": 12644352, "detail": "no memory behind this address", "event": "problem", "fsr_op": 3, "fsr_prot": 0, "image_bytes": 4085, "kind": "unmapped", "known": "reserved by the device (XC2000 flash module 0, physical sector 15)"}
{"event": "result", "message": "every sector written was verified", "ok": true, "skipped": 0, "unmapped": 1, "unmapped_image_bytes": 4085, "what": "write", "written": 205}
```

Those lines were **captured from a run**, not written by hand — a previous version of this
section was hand-written, claimed to be the real thing, and got the `problem` event wrong in
four ways at once, which is a poor thing to hand someone writing a parser. Note in
particular:

* keys are emitted **sorted** (`json.dumps(..., sort_keys=True)`), and addresses are
  integers, not hex strings;
* `problem` events carry **`detail`**, not `message` — `message` belongs to `result`. Mixing
  the two is how a vocabulary this small stops being a contract;
* a `problem` may carry extra keys (`known`, `fsr_op`, `fsr_prot`); treat unknown keys as
  additive and do not require them.

The current build also reports the ROM checksum — of the file before the handshake, and
of the ECU's image with the write laid over it after the pre-flight backup: a `stage` of
`rom-checksum` when it adds up, a `problem` of kind `rom_checksum` when it does not or
cannot be checked. Both carry `field` and `p0601` (the image's own monitor mask: `true`,
`false` or `null`; both `null` when nothing was checked), `label`, and `result` — `true`
when the image is the ECU after this write rather than a file. Those lines are not in the capture above, which was taken
on hardware before they existed.

The default stream has four event types. A `stage` marks a milestone, `progress` includes
`done`/`total`/`unit`, a `problem` records a warning and a `result` describes a phase.

**Job outcome.** With `--progress json --job-summary` a standard `--oneshot`, `--mon-read`,
`--flash` or `--write` job adds a final `summary` event. The same dictionary is available
as `session.outcome`. Reject missing results, any failed phase and a nonzero process exit.
A read needs a successful `read` result. A write needs a successful `write` result and,
in `reliable` mode, a subsequent successful `verify` result. A lost stream or missing
requested summary leaves the caller without a confirmed outcome.

| Field | Interpretation |
|---|---|
| `status` | `read_complete`, `partial_capture`, `read_incomplete`, `write_complete`, `write_refused` or `write_incomplete` |
| `ok`, `exit_code` | Job verdict and engine exit status. Check the process exit as well |
| `verification` | `sector_checksum` for successful fast writes, `final_byte_readback` for successful reliable writes, otherwise `null` |
| `scope`, `backup`, `last_checked_sector` | Requested write region, saved backup details and the last sector with recorded progress, when available |
| `written`, `skipped`, `unmapped_addresses`, `unmapped_regions`, `unplaced_bytes`, `boot_differences` | Review these even after success. Preserved or absent regions can differ from the input file |
| `reference_status`, `path`, `short_by` | Read comparison, saved capture and missing byte count when available |

The summary can contain local paths. Review it before sharing. It does not authorise a restart.

### Read history

The GUI supplies `--read-record-dir DIR` for `--oneshot`. The CLI flag is optional.
After a nonempty synchronized capture is saved, the [history module](../src/openm74/read_record.py)
atomically creates `openm74-read-<uuid>.json`. The record contains local paths,
lengths, SHA-256 digests and the session outcome. It contains no firmware bytes.
Success adds `read_record_path` to the outcome and emits `stage=read-record`
with a `path` field. Failure reports `kind=read_record` and
`read_record_error=record_io` while preserving the original exit code.
There is no record for `--mon-read` or unsynchronized fragments.

Check `bytes`, `requested_bytes`, `flash_bytes` and `outcome_status` separately.
With a positive `--limit` the reference comparison uses a prefix as long as the
actual capture. The record includes `compared_bytes` and `compared_sha256`
alongside the entire reference digest. History verifies both complete files
before opening the pair. Read records are excluded from write continuation.

### Full-image write records

A backed-up `--flash` emits a `stage` named `job-record` with a local `path` under
`--backup-dir`. The caller can also read `session.record_path` and the optional
`record_path` field of the summary. An unfinished record can describe an active
operation. Only the last durable phase and confirmed sectors are known after a crash.

For a continuation, require `--continue-job PATH`, `--yes` and `--confirm-same-ecu`.
The GUI binds `session.reviewed_record` to the absolute path and lowercase SHA-256
of the reviewed file. The engine checks them under a writer lock. Before the first
erase of each attempt it verifies the original backup on disk. An identity match does not prove physical continuity.
The sibling `.lock` file may remain after exit. Its existence alone says nothing
about whether a writer is active.

A failure to persist the final outcome adds `record_error` to the summary and
emits a `problem` of kind `job_record`. Keep the engine verdict separate.
The local JSON contains paths and diagnostic detail. For handover, export a new
text file from the GUI. The [report](../src/openm74/job_report.py) selects only
known evidence and labels missing results as unconfirmed.

### Process exit

**The process exit status agrees with it**: zero only when the job it was asked to do
succeeded. It used to be zero for every outcome, so
`openm74 --flash img.bin --yes && echo ok` printed `ok` over an ECU that had just been left
unwritten — worth knowing if you have a script written against an older build.

Getting that right took two passes, and the second one is worth naming because the trap is
easy to fall into again. `sys.exit(True)` exits **1**: `bool` is a subclass of `int`, and
`sys.exit` passes an int straight through as the status. So the natural-looking
`return ok` at the end of a branch reports every success as a failure and every failure as
a success, and reads correctly at each individual site. Every branch now goes through one
normaliser (`exit_status`), and a test pins the mapping.

This exists because the GUI used to recover its progress bar with a regex over prose and
decide success by searching the log for a sentence, which meant rewording a `print`
statement silently broke the progress bar, and a success printed by an *earlier* operation
could be reported for a later one that failed. A flasher that can say "done, verified"
about a write that did not finish has no business shipping. Group [18] of the fake-ECU tests
holds the contract in place.

## Calling from Python

`klinebsl.main(argv=None, *, log=None, events=None, session=None)` accepts arguments without the
executable name and returns a process exit status. Pass text streams as `log` and `events`
to receive human output and, with `--progress json`, JSON events. The GUI uses this API
without replacing process-wide streams or arguments. Argument parsing may raise `SystemExit`.

Create a fresh `Session` for each operation and pass it as `session`. It owns settings,
log, events and cancellation. Calling `session.request_stop()` from the GUI thread is
preserved even if the worker has not started. Bare `request_stop()` applies only to the
engine's current context. Reusing an object raises `RuntimeError`. Overlapping operations
in one process are still rejected: adapter ownership is not shared between operations.

On GUI close, a write stops at a sector boundary; the window waits for transport cleanup
and the final events. No timeout kills the worker. A read finishes before the window closes.
The operation thread is not a daemon that can be terminated with the GUI.

Build and check the Python distribution with `uv build`, then
`uv run python tools/check_package.py`. The latter installs the wheel outside the checkout
and checks imports, the entry point and packaged resources. Regression checks for session
output and failure cleanup are in `tests/test_session.py`.

## Building the application

One script, whichever platform you are on — a second builder is how the platform nobody
built this week quietly stops producing a working artifact.

Use Python 3.10 or newer to build a bundle. Running from source still supports Python 3.9.

```
uv sync
uv run python tools/build_exe.py
```

| Platform | Produces |
|---|---|
| Windows | `dist/openm74.exe` |
| macOS | `dist/openm74.app` and the `.zip` of it, hashed |
| Linux | `dist/openm74` |

**On Debian and Ubuntu** you also need two system packages that are not Python
dependencies and so are not in `uv sync`: `python3-tk` for the interface, and
`libpython3-dev` — PyInstaller needs Python's *shared* library, which these distributions
package separately from the interpreter, and without it a onefile build stops before it
starts. The build script recognises that particular failure and names the package.

The build script runs the result before calling it built, and the self-test checks the
things that can *only* break inside a bundle: that the assembled stages travelled (without
them the byte-for-byte check against the assembler's output silently becomes a no-op), that
serial-port enumeration still works (on macOS pyserial reaches IOKit through `ctypes`, which
the bundler explicitly declines to trace), and that Tk can open a window at all. A
successful PyInstaller run says nothing about any of that.

None of these are **signed by a paid identity.** Windows SmartScreen will call the .exe an
unknown publisher and single-file packing occasionally trips antivirus heuristics; macOS
will refuse the .app on first launch until you right-click → Open. Signing costs money this
project does not spend. PyInstaller builds are also **not reproducible**, so "verify it by
rebuilding" is not an honest instruction — which is exactly why the dependency list is
Python's standard library plus pyserial, and building your own copy takes a minute.

The macOS bundle is ad-hoc signed (which is what lets it run on Apple Silicon at all) and
declares its minimum macOS version, read out of the built binary rather than guessed —
without it an older Mac does not refuse the app politely, it dies in the dynamic linker and
looks like a corrupt download.

## Tests

```
uv run python tests/test_monitor_offline.py    # blob vs assembler, patch sites, gate, framing
uv run python tests/test_monitor_fakeecu.py    # end-to-end against a simulated ECU
uv run python tests/test_session.py            # session lifetime, cancellation and file I/O
uv run python tests/test_usability_trial.py    # offline training files and write refusal
uv run python tests/test_job_report.py         # handover, privacy and invalid records
uv run python tests/test_checksum.py           # ROM checksum arithmetic, reserved sector
uv run python tools/check_checksum_corpus.py   # checksum + P0601 mask on 120 images; skips without them
uv run python tools/check_gui_platform.py      # the GUI's platform assumptions, on this OS
uv run python tools/build_stages.py            # the .bin files vs the .asm they came from
uv run python tools/check_docs_parity.py       # every number and identifier, English vs Russian
```

The simulated ECU speaks the real wire protocol, models flash the way the part behaves
(erase reads back as `0x00`, programming only turns bits on) and can dirty the line the
way real hardware does. It has caught real defects that hardware runs did not.

The documentation check compares what a translation has no business changing: numbers
written as digits, hex addresses, anything in backticks, and link targets. It cannot read
prose and does not try. Every documentation drift this project actually suffered was one of
those four — a per-sector cost that said 2.05 s in one place and 2.64 in another, a probe
count of 48 against 16, an English help text still promising "about an hour" where the
Russian said thirteen minutes. A human reading either half alone caught none of them.

The platform check exists because the GUI's two failure modes across platforms are silent
ones: modifier-key bits differ (Command arrives as a different bit than Control, so a
Ctrl-only handler makes the log uncopyable on macOS) and the connector diagram is laid out
in pixels against fonts that are whatever each platform calls its UI face. Neither raises
an exception — the drawing just becomes wrong. So it synthesises the keystrokes and measures
every string against the cell it has to fit in.

---


## Offline research checkpoint

CAN/firmware analysis is paused pending bench evidence. Start at
[RESEARCH.md](RESEARCH.md) for the evidence index, optional Ghidra reproduction and
restart boundaries. Research tools are not part of the production transport.

```
uv run python tools/check_research_evidence.py  # archived source hashes and corpus references
uv run python tools/check_can_crc_hypothesis.py # numerical model only, no supplied firmware
uv run python tools/check_can_reply_matching.py # synthetic reply faults
uv run python tools/check_can_fifo_barrier.py   # bounded abstract queue model
```

These run without an ECU, firmware files or Ghidra and are included in CI. They do not
validate hardware or rerun the archived firmware execution. Preserve report/source hash
consistency; changing a Ghidra script requires rerunning its reviewed-image wrapper.
