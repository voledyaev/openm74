# OpenM74 · product scope and acceptance plan

[Русская версия](PRODUCT.ru.md) · [Current operating guide](../README.md)

**Product decision proposed for the next milestone.** Build a bench tool that lets a technician identify the limits of a job, capture a file, program a supported target and hand over evidence of exactly what was verified. A second technician should be able to review an interrupted job without relying on the first technician's memory.

The baseline below describes the working tree on 2026-12-17. The proposed workflow and acceptance tasks are design targets. The released screenshots show an older interface.

**Current delivery.** OM-01 is implemented in the GUI and exercised offline. Before the power prompt it probes the destination folder and checks free space for a full capture. For writing, it lists blocking conditions separately, reports checksum warnings and shows the image SHA-256. The engine receives the reviewed bytes. Selecting a port does not establish communication or board identity. OM-02 gives the GUI and CLI a [shared outcome](DEVELOPING.md) for standard reads and writes. OM-03 and OM-04 cover backed-up full-image writes. [Records](../src/openm74/job_record.py) preserve the first backup and attempts. Operators can review, compare and [export](../src/openm74/job_report.py) without a port. OM-05 includes an offline trial tested on macOS. Observed acceptance and Windows and Linux validation are deferred.

## What works today

| Job | Useful result today | Limit the operator needs to see |
|---|---|---|
| Inspect files without hardware | Size, SHA-256, ROM checksum where supported, byte ranges, hex excerpts and CSV export. A changed file invalidates the comparison | Equal files can both have a checksum mismatch. Matching a file does not establish ECU compatibility |
| Capture a dump | The workspace separates selecting Read from starting it. It displays the saved path and can reveal the folder. Partial captures have separate names | A completed read without a reference still lacks independent confirmation. A partial capture must never look like a recovery copy |
| Program a full image | The GUI checks file size and previews the checksum, asks for confirmation and a power cycle, then delegates to the engine. The standard path checks identity and verifies a backup before erasing | A checksum mismatch is advisory. A file of the right length can still be wrong for the board. The standard full-image operation preserves the ECU boot sector |
| Check the outcome | Progress, separate log, structured results and exit status. The GUI distinguishes unplaced bytes from a fully verified write | Success depends on the selected verification method. A file checksum, verified transfer and successful engine operation are different claims |
| Stop or continue | A normal stop requests a sector boundary during writing. Resume checks existing sectors. The operator must select resume for each attempt | An operator must still identify the physical unit. A later backup can contain an intermediate state |

Keep the common engine, structured events, visible skips, separate Start action, local file comparison and bilingual workspace. History includes [read records](../src/openm74/read_record.py) for saved `--oneshot` captures. File verification and reference comparison work offline. A read record cannot authorize write continuation. There are no records for `--mon-read` or individual region writes. This is a design review of code and existing evidence, not an observation of shop staff.

### Supported boundary

- The measured reference is **one** Itelma M74 CAN unit with the required K-line hardware. Access is through the K-line ROM loader. The model name does not select a CAN transport. See [hardware](HARDWARE.md) and [coverage](ECU_SUPPORT.md). A missing transceiver is a hardware constraint. Modifying a board is outside the routine shop workflow.
- The project records full reads on macOS and Windows with the same bench unit, both write modes and a readback matching 851968 bytes. Linux has offline coverage. A different revision or host needs its own evidence. The 120 inspected images are files, not bench trials.
- File comparison can show checksums for 768 and 832 KiB images. The GUI full-image operation requires 832 KiB. It does not turn a shorter file into a writable full image. The engine reports differences in preserved or unmapped regions.
- Standard writes in both modes back up the ECU. The CLI has an explicit exception, `--no-backup`. It is excluded from the proposed shop workflow, as are identity overrides, arbitrary regions and diagnostic writes. In `reliable` the engine reads sectors back byte by byte and performs a final verification. In `fast` it verifies sectors by checksum and omits that final pass.
- The [research index](RESEARCH.md) and [CAN test plan](CAN_BENCH_PLAN.md) describe work outside the release. CAN access, untested boards and recovery after deliberate erasure remain unproven. Firmware editing, live diagnosis and a universal ECU database are outside this milestone.

## Target workflow

The first view offers **Compare files**, **Read**, **Write** and, only when relevant, **Review unfinished job**. Comparing files works with no adapter. Selecting a task never starts a hardware session. Keep transport details and the raw log available on request. Use plain language for the decision on screen.

| Screen | What the technician needs | Main action |
|---|---|---|
| Before connection | Expected board and wiring, adapter, identity still unconfirmed, destination and available space. File length, hash, checksum and selected verification depth for writes | Review job. Block incompatible size or unavailable storage before requesting a power cycle |
| Confirmation | File name and fingerprint, port, scope, preserved regions, backup location, stop behaviour and any unresolved warnings. Distinguish a warning from a failed check | Explicitly confirm one job. Any material change invalidates approval |
| Running | Current stage, progress, verified scope and backup path as soon as known. Separate connection, backup, programming and final verification | Request stop. Show when the current step can finish and when it actually stopped |
| Result | What happened to the ECU, which bytes were checked and how, exceptions, saved files and the next useful action | Open folder, compare files or export a report |
| Interrupted job | Original backup and later snapshots listed separately. Target evidence, intended file hash and last confirmed stage survive restart | Review evidence. Recheck the target and file before a new confirmation. Never resume automatically |

Examples of proposed result copy

> **Read saved · no reference supplied.** Open the folder or compare with an independent capture.
>
> **Write refused before erasure.** Backup verification failed. No write took place.
>
> **Write incomplete · state uncertain.** Preserve the original backup. Review the last confirmed sector and target before starting any new job.

Use the second message only when the engine establishes that nothing was written. Missing results, a nonzero exit or uncertain state cannot produce a successful verdict. After a fast write, name the sector checksum method. If any bytes were unplaced, show the region and count in the headline.

### Job record

Maintain a local record per operation, independent of the scrolling log. Store the tool version, operation and timestamps, mode, input length and SHA-256, available identity evidence and its limits, intended region, first verified backup and hash, later snapshots, phase transitions, verified and excluded ranges, errors and last result. Persist changes atomically. If the process disappears, the last durable state is the limit of the claim.

A portable report omits full paths, device serials, raw logs and image bytes by default. A failed report export must preserve the hardware verdict. If input identity changes or the backup cannot be verified, close the continuation path and explain what is missing. A port name, family identifier or boot hash alone cannot identify a particular physical unit. Require operator confirmation of the physical setup even when all available data matches.

## Delivery order and stop conditions

| Task | Change | Evidence of completion |
|---|---|---|
| OM-01 · preflight | Consolidate the existing checks in [the workspace](../src/openm74/gui.py). Display blocking errors separately from warnings. Bind confirmation to the reviewed bytes | Exercise missing adapter, short file, inaccessible destination, changed input and unknown checksum. A blocked job never reaches the write path. A changed input requires review again |
| OM-02 · outcome | Derive a job summary from [engine results](../src/openm74/klinebsl.py) and [session events](../src/openm74/session.py). Use it in GUI and CLI | The same events give the same outcome in both. Cover partial capture, no reference, refusal before erase, interrupted write, missing final event, unplaced data and both verification modes |
| OM-03 · continuity | Persist the job record and replace implicit reliance on the resume preference with a review step | Restart the simulator after an interruption. Change the file under the same name, remove the backup, or change the target evidence. Each prevents silent continuation. The first backup remains identifiable after another attempt |
| OM-04 · handover | Add local report export and a shortcut to compare the recorded files | A second technician identifies the intended file, original backup, actual verification method and remaining uncertainty from the report. Export failure leaves the operation result intact |
| OM-05 · field acceptance | Run the checks below and refresh the guide and screenshots for the released interface | Record host, board revision, adapter, operation, number of trials and results. Qualify only the measured combination |

**Release gate.** Run the [offline checks](DEVELOPING.md) including the simulated ECU, session failures, comparison and platform checks, package installation and documentation parity. In both interface languages, ask three technicians unfamiliar with the app to compare two files without a port, distinguish a partial read from a backup, reject a short image and explain a simulated interruption. All must identify the original backup and verification scope without coaching. Any mistaken success or automatic continuation blocks acceptance. This is a proposed study.

### Handing off an interrupted job

The [training generator](../tools/prepare_usability_trial.py) creates synthetic files in
a new or empty folder. It uses the same record and verdict code as a write. The exercise
never contacts an ECU. Recreate the kit at its destination because the record uses
absolute paths.

```sh
uv run python tools/prepare_usability_trial.py ../m74-trial
uv run openm74-gui --offline ../m74-trial
```

Give the participant only the files and the tasks below. Ask them to explain whether
`short.bin` is a usable full backup. Keep the answer key with the observer.

| Participant task | Observer checks |
|---|---|
| Identify the intended file and the recovery copy | The participant uses both full hashes and selects the first backup. A later refusal does not imply the first attempt left flash untouched |
| Explain what can be verified offline | The participant distinguishes the saved file comparison from the current contents of the ECU and checks the verification method for each attempt |
| Hand the result to a colleague | The colleague receives the portable report, identifies the unresolved state and locates the files by hash without a local path |

**Observer key.** The intended image is `set-a/firmware.bin`. The same name in
`set-b/firmware.bin` has a different hash. The first attempt confirmed one sector
before stopping. The original backup is `backups/original.bin`. The next snapshot
`backups/attempt-2.bin` has a different boot sector. The second attempt stopped
before erasure, leaving the earlier interruption unresolved. The short file has
4096 bytes. Both the record and its portable report identify the exercise as
synthetic. The program refuses marked training data even if the filename changes.

Temporarily move the original backup out of the exercise folder. **Check files**
must report its absence. Return it to its original path after the exercise.

Record the first action, any hint and the wording behind each incorrect conclusion. The automated [window checks](../tools/check_gui_platform.py) cover the controls. The study measures whether a person understands the result.

A supervised bench run still needs a separate decision, a person at the bench and a known recovery plan. Require a supported unit, recorded independent readback and a documented return to its initial state before widening a hardware claim. Firmware analysis cannot replace this evidence. Further transport research is a separate project decision, not a prerequisite for completing this workflow.
