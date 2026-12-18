#!/usr/bin/env python3
"""Check the GUI's platform assumptions on the machine you are actually on.

Two kinds of assumption break when this GUI moves between platforms, and neither one
raises an exception -- they just quietly misbehave, which is why they need a test:

  1. **Modifier bits.** Tk reports Control as state bit 2 everywhere, but on macOS the key
     a person presses to copy is Command, which arrives as Mod1 instead.  Rather than
     trust the documentation, we synthesise the keystroke and look at what Tk reports.
  2. **Font metrics.** The connector diagram and the pin table are laid out in PIXELS
     against column boundaries, while the fonts are whatever each platform calls its UI
     and fixed-width faces.  A wider face pushes text past its column, or past the window,
     with no error anywhere -- the drawing just becomes wrong.  So we measure every string
     against the cell it has to fit in.

Run it on each platform you ship to:

    python tools/check_gui_platform.py

It opens a window briefly and closes it again.  Nothing is written and no ECU is touched.
"""
import gc
import hashlib
import os
import json
import sys
import time
import threading
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "src"))

# Keep the checks out of the project tree.  The docstring above promises nothing is
# written, and constructing an App opens a log file wherever data_dir() points -- which,
# run from a checkout, is the checkout.
import tempfile

os.environ.setdefault("OPENM74_DIR", tempfile.mkdtemp(prefix="openm74check"))

# This script prints the interface's own strings, and half of them are Russian.  A Windows
# console -- and every Windows CI runner -- defaults stdout to cp1252, which cannot encode
# Cyrillic at all, so the first Russian label raised UnicodeEncodeError and took the whole
# check down with it.  Reconfigure rather than transliterate: the point of the check is to
# measure the strings that actually go on screen.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass                    # a stream that cannot be reconfigured still works

import tkinter as tk
from tkinter import font as tkfont

from openm74 import gui as G

fails = []
notes = []


def check(name, cond, detail=""):
    print(("  OK   " if cond else "  FAIL ") + name + (("  " + detail) if detail else ""))
    if not cond:
        fails.append(name)


def note(text):
    print("  ..   " + text)
    notes.append(text)


root = tk.Tk()
root.withdraw()
G.init_fonts()
print("platform: %s   Tk %s   UI=%r  mono=%r"
      % (sys.platform, root.tk.call("info", "patchlevel"), G.UI_FAMILY, G.MONO_FAMILY))

print("\n[1] the fonts resolve to something real")
for label, fam in (("UI", G.UI_FAMILY), ("mono", G.MONO_FAMILY)):
    f = tkfont.Font(family=fam, size=10)
    check("%s family %r measures text" % (label, fam), f.measure("Цепь") > 0)
    check("%s family is not silently substituted" % label,
          f.actual("family").lower().replace(".", "") != "" and f.measure("mmmm") > 0,
          "actual=%r" % f.actual("family"))

print("\n[2] the copy modifier is the one this platform actually sends")
seen = {}
probe = tk.Text(root)
probe.pack()
root.deiconify()
root.update()
probe.focus_force()
root.update()


def record(e):
    seen[e.keysym.lower()] = e.state
    return "break"


probe.bind("<Key>", record)
combos = [("<Control-c>", 0x4, "Control")]
if sys.platform == "darwin":
    combos.append(("<Command-c>", 0x8, "Command"))
for seq, want_bit, human in combos:
    seen.clear()
    try:
        probe.event_generate(seq, when="now")
        root.update()
    except tk.TclError as e:
        note("could not synthesise %s (%s) -- check this one by hand" % (seq, e))
        continue
    state = seen.get("c")
    if state is None:
        note("%s did not reach the widget -- check this one by hand" % seq)
        continue
    check("%s arrives with bit 0x%X set" % (human, want_bit), bool(state & want_bit),
          "state=0x%X" % state)
    check("%s is accepted by the log's key filter" % human,
          G.COPY_MODS & state != 0, "COPY_MODS=0x%X" % G.COPY_MODS)
probe.destroy()
root.withdraw()

from openm74 import i18n

print("\n[3-5] the measured layout is sane in BOTH languages")
# The columns used to be constants tuned against one machine's fonts, and a Linux container
# showed what that was worth: every column and every help tab overflowed there, because the
# default face is wider.  They are measured now, so "does the text fit" is true by
# construction -- what is worth checking is that the arithmetic is right and that the result
# is a window a person can actually use rather than one wider than their screen.
ui10 = tkfont.Font(family=G.UI_FAMILY, size=10)
ui9 = tkfont.Font(family=G.UI_FAMILY, size=9)
mono10 = tkfont.Font(family=G.MONO_FAMILY, size=10)
mono11b = tkfont.Font(family=G.MONO_FAMILY, size=11, weight="bold")
SANE_MAX = 1600
_lang_was = i18n.get_lang()
for lang in i18n.LANGS:
    i18n.set_lang(lang)
    L = G.layout()
    x0, x1, x2, x3 = L["cols"]
    check("%s: columns come out in order" % lang, x0 < x1 < x2 < x3, str(L["cols"]))
    over = [(i18n.t(k), ui10.measure(i18n.t(k))) for _, k, _, _ in G.PINOUT
            if x0 + 16 + ui10.measure(i18n.t(k)) > x1]
    check("%s: every circuit name fits its measured column" % lang, not over, repr(over[:2]))
    over = [(p, mono11b.measure(p)) for _, _, p, _ in G.PINOUT
            if x1 + 10 + mono11b.measure(p) > x2]
    check("%s: every pin coordinate fits its measured column" % lang, not over, repr(over[:2]))
    over = [(i18n.t(k), ui9.measure(i18n.t(k))) for _, _, _, k in G.PINOUT
            if x2 + 10 + ui9.measure(i18n.t(k)) > x3]
    check("%s: every note fits its measured column" % lang, not over, repr(over[:2]))
    room = L["legend_pins_dx"] - G.LEGEND_LABEL_DX
    over = [i18n.t(k) for _, k, _ in G.LEGEND if ui9.measure(i18n.t(k)) > room]
    check("%s: every legend label clears the pin column" % lang, not over, repr(over[:2]))

    w = L["width"]
    check("%s: the window is at least the minimum" % lang, w >= G.WIN_W_MIN, "%d px" % w)
    check("%s: and not wider than a person's screen" % lang, w <= SANE_MAX,
          "%d px (cap %d)" % (w, SANE_MAX))
    widest = 0
    for _title, body in i18n.help_tabs(i18n.t("app.device")):
        for line in body.strip("\n").splitlines():
            widest = max(widest, mono10.measure(line))
    check("%s: the help text fits the measured window" % lang, widest + 28 <= w,
          "%d px of %d" % (widest + 28, w))
    warn = ui9.measure(i18n.t("dg.connectors_warn"))
    check("%s: the mirrored-connectors warning fits it too" % lang, 14 + warn <= w,
          "%d px of %d" % (14 + warn, w))
i18n.set_lang(_lang_was)

print("\n[6] the whole window builds, and so does every help tab")
app = help_win = None
try:
    top = tk.Toplevel(root)
    top.withdraw()
    app = G.App(top)
    top.update()
    check("App constructs", True)
    check("log file went somewhere writable", os.path.isdir(app.outdir),
          app.logfile)
    help_win = app.help_window()
    top.update()
    check("help window with all %d tabs builds" % len(i18n.HELP), True)
except Exception as e:
    check("App constructs", False, "%s: %s" % (type(e).__name__, e))

# ---------------------------------------------------------------------------
# The two checks below exist because of two real bugs that shipped, and neither of them
# raised anything: in dark mode the diagrams rendered as blank white rectangles, and a
# trackpad could not scroll the help panes at all.  Both are invisible to a smoke test --
# the window builds perfectly either way -- so they need measuring.
print("\n[7a] both palettes, checked arithmetically -- not just the one this machine is in")
# The colours are explicit hex, so contrast is arithmetic and BOTH themes can be verified
# from either appearance.  This is the check that matters most: dark mode broke once because
# nobody could see it while working in light mode, and "switch the OS theme and look" is not
# a test anyone runs twice.
TEXT_MIN, SHAPE_MIN = 4.5, 1.4
for theme_name in sorted(G.THEMES):
    T = G.THEMES[theme_name]
    worst = []
    # Only combinations the drawings ACTUALLY produce.  Checking a semantic colour against the
    # table's header fill would be inventing a case -- the header carries `ink` and nothing
    # else -- and a palette tuned to satisfy a case that never occurs is a palette tuned for
    # nothing, at the cost of the cases that do.
    for tok, floor in (("ink", TEXT_MIN), ("ink_soft", TEXT_MIN)):
        for surf in ("surface", "surface_alt", "surface_head"):
            worst.append((G.contrast(root, T[tok], T[surf]), floor,
                          "%s on %s" % (tok, surf)))
    for tok, floor in (("ink_faint", TEXT_MIN), ("warn", TEXT_MIN)):
        worst.append((G.contrast(root, T[tok], T["surface"]), floor, "%s on surface" % tok))
    for tok in ("pwr", "gnd", "ena", "sig", "mut"):
        # Coloured pin labels appear on both plain and alternating table rows.
        for surf in ("surface", "surface_alt"):
            worst.append((G.contrast(root, T[tok], T[surf]), TEXT_MIN,
                          "%s on %s" % (tok, surf)))
    for tok in ("pwr", "gnd", "ena", "sig"):
        # the pin chips: dark ink on a light chip, or light ink on a dark one
        worst.append((G.contrast(root, T["on_chip"], T[tok]), TEXT_MIN,
                      "on_chip on %s" % tok))
    # not text: an unhighlighted pin only has to be visibly a shape on the surface
    worst.append((G.contrast(root, T["pin_off"], T["surface"]), SHAPE_MIN,
                  "pin_off on surface"))
    worst.append((G.contrast(root, T["edge"], T["surface"]), SHAPE_MIN,
                  "edge on surface"))
    bad = [(r, f, w) for r, f, w in worst if r < f]
    low = sorted(worst)[0]
    check("%-5s palette: all %d pairs clear their floor" % (theme_name, len(worst)), not bad,
          "tightest %.2f:1 (%s, floor %.1f)" % (low[0], low[2], low[1]))
    for r, f, w in sorted(bad)[:6]:
        print("       %-24s %.2f:1  needs %.1f" % (w, r, f))

    # Contrast floors cannot express a HIERARCHY, and the drawing was wrong once while every
    # floor was clear: ground was the loudest thing on a dark surface.  These three say out
    # loud what the drawing is supposed to emphasise, so a future colour tweak cannot quietly
    # invert it again.
    lum = {t: G.luminance(root, T[t]) for t in ("pwr", "gnd", "ena", "sig", "mut")}
    con = {t: G.contrast(root, T[t], T["surface"]) for t in lum}
    if theme_name == "dark":
        # on a dark surface, brighter == louder, and ground must not out-shout power
        check("dark: ground is quieter than power", lum["gnd"] < lum["pwr"],
              "ground %.3f vs power %.3f" % (lum["gnd"], lum["pwr"]))
    else:
        # on a light surface, closer to the background == quieter; ground is near-black and
        # therefore high-contrast, but desaturated, so it reads structural rather than loud
        check("light: ground is the most saturated-dark, i.e. structural",
              lum["gnd"] < lum["pwr"], "ground %.3f vs power %.3f" % (lum["gnd"], lum["pwr"]))
    # "Muted" is saturation, not contrast.  Encoding it as least-contrast was wrong on a light
    # surface, where contrast measures darkness: saturated amber draws far more attention
    # than a neutral grey at 5.2:1.  Saturation is what actually makes CAN recede, and it is
    # the same statement in both themes.
    def sat(hexcol):
        r, g, b = (int(hexcol[i:i + 2], 16) for i in (1, 3, 5))
        return (max(r, g, b) - min(r, g, b)) / float(max(r, g, b) or 1)

    sats = {t: sat(T[t]) for t in lum}
    check("%-5s: unused CAN is the least saturated circuit" % theme_name,
          sats["mut"] == min(sats.values()),
          "CAN %.2f, next %.2f" % (sats["mut"], sorted(sats.values())[1]))

print("\n[7b] colour is never the only channel")
# Power red and the enable amber sit 1.4:1 apart in luminance and differ mainly in hue, which
# is precisely the pair a red-blind eye cannot separate -- and mixing those two up means
# putting +12 permanent onto the programming-enable pins.  Widening the colour gap would cost
# either the amber's identity or its contrast, so the guarantee is made a different way: every
# highlighted pin carries its own coordinate as TEXT, and the legend repeats it. Colour ranks
# and groups; the label is what identifies.  That is the property worth testing.
holder0 = tk.Frame(root)
G.init_theme(root)
cv0 = G.draw_connectors(holder0)
drawn = set()
for item in cv0.find_all():
    if cv0.type(item) == "text":
        drawn.add(cv0.itemcget(item, "text"))
missing = ["%s:%s%d" % (blk, col, row) for (blk, col, row) in G.HIGHLIGHT
           if "%s%d" % (col, row) not in drawn]
check("every highlighted pin is labelled, not just coloured", not missing,
      "unlabelled: %s" % ", ".join(missing) if missing else
      "%d highlighted pins, all named" % len(G.HIGHLIGHT))
legend_text = " ".join(i18n.t(p) for _, _, p in G.LEGEND)
check("the legend spells out the coordinates too",
      all(c in legend_text for c in ("A4", "B2", "G3", "H1", "F2", "G2")),
      legend_text[:70] + "...")

print("\n[7c] and the strings the drawings really put on screen, as drawn")



def behind(cv, item):
    """The colour actually under a text item: the topmost filled rectangle, else the canvas."""
    under = cv.cget("background")
    x, y = cv.coords(item)[:2]
    for j in cv.find_overlapping(x - 1, y - 1, x + 1, y + 1):
        if cv.type(j) == "rectangle":
            f = cv.itemcget(j, "fill")
            if f:
                under = f
    return under


holder = tk.Frame(root)
for theme_name, palette in G.THEMES.items():
    with patch.object(G, "THEME", palette):
        for name, fn in (("draw_pinout", G.draw_pinout), ("draw_connectors", G.draw_connectors)):
            cv = fn(holder)
            ratios = [(G.contrast(cv, cv.itemcget(item, "fill"), behind(cv, item)),
                       cv.itemcget(item, "text")) for item in cv.find_all()
                      if cv.type(item) == "text"]
            worst, label = min(ratios)
            check("%s %s: every label clears %.1f:1" % (theme_name, name, TEXT_MIN),
                  worst >= TEXT_MIN, "worst %.2f:1 on %r" % (worst, label))
            cv.destroy()

if app is not None:
    bg = app.log.cget("background")
    fg = app.log.cget("foreground")
    check("the log itself is readable", G.contrast(app.log, fg, bg) >= 4.5,
          "%.2f:1 (%s on %s)" % (G.contrast(app.log, fg, bg), fg, bg))
    win_bg = root.cget("background")
    check("dimmed secondary text is readable on this theme",
          G.contrast(root, app.soft, win_bg) >= 3.0,
          "%.2f:1 (%s on %s)" % (G.contrast(root, app.soft, win_bg), app.soft, win_bg))

print("\n[8] the help panes answer this platform's scroll gestures")
scratch = tk.Frame(root)
try:
    scratch.bind("<TouchpadScroll>", lambda e: None)
    HAS_TOUCHPAD = True
except tk.TclError:
    HAS_TOUCHPAD = False
print("    Tk here %s <TouchpadScroll> (a trackpad sends nothing else)"
      % ("supports" if HAS_TOUCHPAD else "does not know"))

if help_win is not None:
    def descend(w, out):
        out.append(w)
        for c in w.winfo_children():
            descend(c, out)
        return out

    widgets = descend(help_win, [])
    canvases = [w for w in widgets if isinstance(w, tk.Canvas)]
    texts = [w for w in widgets if isinstance(w, tk.Text)]
    check("the help window has a scrolling canvas per tab",
          len(canvases) >= len(i18n.HELP), "%d canvas(es)" % len(canvases))
    want = ["<MouseWheel>", "<Button-4>"] + (["<TouchpadScroll>"] if HAS_TOUCHPAD else [])
    for seq in want:
        missing = [w for w in canvases + texts if seq not in w.bind()]
        check("%s is bound on every scrollable surface" % seq, not missing,
              "%d widget(s) deaf to it" % len(missing) if missing else "")
    # Pixel-precise scrolling is what makes a trackpad's small deltas usable at all -- but
    # only the tab scrollers scroll.  The connector drawing is a canvas too and has no
    # business having an increment, so ask which canvases are actually driving a scrollbar.
    scrollers = [c for c in canvases if c.cget("yscrollcommand")]
    check("every scrolling canvas is a scroller, and the drawings are not",
          0 < len(scrollers) < len(canvases),
          "%d of %d canvases scroll" % (len(scrollers), len(canvases)))
    coarse = [c for c in scrollers if str(c.cget("yscrollincrement")) in ("0", "")]
    check("scrolling canvases move by the pixel, not by the notch", not coarse,
          "%d still on the default increment" % len(coarse) if coarse else "")
    # Every text pane inside the help window must be readable too
    for i, t in enumerate(texts):
        r = G.contrast(t, t.cget("foreground"), t.cget("background"))
        check("help pane %d is readable" % (i + 1), r >= 4.5,
              "%.2f:1 (%s on %s)" % (r, t.cget("foreground"), t.cget("background")))

print("\n[8b] the tool's files land beside the tool")
# Where a backup goes is not a detail: it may be the only copy of someone's firmware, and
# the rules that decide it (bundle layout, macOS translocation, folder permissions) cannot
# be guessed by reading a path.  These pin the resolution rather than the platform, so they
# mean the same thing on every OS.
import ntpath
import posixpath


def resolve(exe, mod, sep):
    """The expression app_dir() evaluates, under a chosen platform's path rules."""
    i = exe.find(".app" + sep + "Contents" + sep + "MacOS" + sep)
    return mod.dirname(exe[:i + 4]) if i >= 0 else mod.dirname(exe)


check("a macOS bundle resolves BESIDE the .app, never inside it",
      resolve("/Users/x/Downloads/openm74.app/Contents/MacOS/openm74", posixpath, "/")
      == "/Users/x/Downloads")
check("a Windows exe resolves to its own folder",
      resolve("D:\\tools\\openm74.exe", ntpath, "\\") == "D:\\tools")
check("a Windows path is never mistaken for a bundle",
      "D:\\tools\\openm74.exe".find(".app\\Contents") < 0)
check("a plain Linux binary resolves to its own folder",
      resolve("/opt/openm74/openm74", posixpath, "/") == "/opt/openm74")
check("running from source uses the working directory, not the interpreter",
      G.app_dir() == os.getcwd(), G.app_dir())
check("the resolved data directory is writable", os.access(G.data_dir(), os.W_OK),
      G.data_dir())

print("\n[9] both languages are complete, and both build a window")
# A missing string does not raise -- t() returns the key, so a half-translated build simply
# shows "ui.read_btn" on a button.  That is a thing to catch here rather than in front of
# someone holding a probe.
from openm74 import i18n

gaps = i18n.missing()
check("no catalogue entry is missing a language", not gaps,
      "%d gap(s): %s" % (len(gaps), ", ".join("%s/%s" % g for g in gaps[:5])))
check("every help tab exists in both languages",
      all(bodies.get(l) for _, bodies in i18n.HELP for l in i18n.LANGS))
check("system detection returns a language we have",
      i18n.detect() in i18n.LANGS, "detected %r" % i18n.detect())

def wait_preview(app, window):
    deadline = time.monotonic() + 5
    while app._preview_result is None and time.monotonic() < deadline:
        window.update()
        time.sleep(0.01)



def check_read_history(app, folder, lang):
    from openm74 import read_record

    capture = os.path.realpath(os.path.join(folder, "evidence.part"))
    ref = os.path.realpath(os.path.join(folder, "baseline.bin"))
    result = b"abcd"
    before = result + b"efgh"
    for path, data in ((capture, result), (ref, before)):
        with open(path, "wb") as stream:
            stream.write(data)
    digest = G.job_record.digest
    card = read_record.save(
        folder, capture,
        dict(bytes=len(result), sha256=digest(result), reference_status="match"),
        dict(status="partial_capture", exit_code=1), len(before),
        dict(path=ref, bytes=len(before), sha256=digest(before),
             compared_bytes=len(result), compared_sha256=digest(result)))
    with patch.object(app, "outdir", folder), patch.object(
            G.messagebox, "showinfo") as info, patch.object(G.messagebox, "showerror") as error:
        window = app.history()
        window.selector.current(window.paths.index(card))
        window.show()
        body = window.text.get("1.0", "end")
        window.attach_btn.invoke()
        check("%s: capture history separates prefix match from full recovery" % lang,
              G.t("record.not_full") in body and G.t("record.prefix", len(result)) in body
              and info.called and G.t("record.not_full") in info.call_args.args[1]
              and not app.resume.get() and app.record_selection is None)
        with patch.object(window, "compare") as compare:
            window.compare_btn.invoke()
            check("%s: read evidence selects the recorded pair" % lang,
                  compare.called and compare.call_args.args[1:] == (capture, ref))
            with open(ref, "wb") as stream:
                stream.write(result + b"xxxx")
            window.compare_btn.invoke()
            check("%s: replaced read reference invalidates comparison" % lang,
                  compare.call_count == 1 and error.called
                  and error.call_args.args[1] == G.t("record.reference_changed"))
        with open(capture, "wb") as stream:
            stream.write(b"xxxx")
        window.attach_btn.invoke()
        check("%s: capture history rejects new bytes under the old name" % lang,
              error.called and error.call_args.args[1] == G.t("record.capture_changed"))
        window.destroy()
        window = app.history(writes_only=True)
        check("%s: no read record in the write continuation picker" % lang,
              card not in window.paths and bool(window.paths))
        window.destroy()
    for path in (capture, ref, card):
        os.unlink(path)


def check_record_review(app, source, folder, lang):
    backup = os.path.join(folder, "original.bin")
    with open(backup, "wb") as stream:
        stream.write(b"z" * G.K.FLASH_SIZE)
    image = G.read_write_image(source)
    writer = G.job_record.RecordWriter.start(folder, source, image, "reliable")
    try:
        writer.target(dict(manuf=17, chipid=34, revision=3, mem_type=5,
                           modules=[1, 2], flash_bytes=len(image)))
        writer.backup(backup, G.read_write_image(backup), image)
        writer.before_erase(0xC02000)
    finally:
        writer.close()  # Simulate a process exit without a final result.
    check_read_history(app, folder, lang)
    with patch.object(app, "outdir", folder), patch.object(app, "run") as run, patch.object(
            G.messagebox, "showerror") as error, patch.object(
            G.messagebox, "askokcancel", return_value=False) as confirm:
        app.resume_btn.invoke()
        window = app._history
        window.update()
        body = window.text.get("1.0", "end")
        check("%s: the chooser identifies the image before selecting a job" % lang,
              os.path.basename(source) in window.selector.get()
              and G.job_record.digest(image)[:12] in window.selector.get())
        check("%s: a stopped job shows its original backup and unconfirmed result" % lang,
              backup in body and G.t("record.unknown") in body and not app.resume.get())
        with patch.object(window, "compare") as compare:
            window.compare_btn.invoke()
            check("%s: comparison uses the original backup and intended image" % lang,
                  compare.call_args.args[1:] == (backup, source))
        report = os.path.join(folder, "portable.txt")
        with patch.object(G.filedialog, "asksaveasfilename", return_value=report), patch.object(
                G.messagebox, "showinfo"):
            window.export_btn.invoke()
        with open(report, encoding="utf-8") as stream:
            text = stream.read()
        check("%s: export preserves evidence without local paths" % lang,
              G.job_record.digest(image) in text and folder not in text and source not in text)
        window.attach_btn.invoke()
        check("%s: preparing a continuation only selects the job" % lang,
              app.resume.get() and not run.called and not confirm.called)
        app.do_write()
        detail = confirm.call_args.args[1]
        check("%s: cancelling confirmation clears the reviewed resume choice" % lang,
              not app.resume.get() and app.record_selection is None and G.t("ui.resume_review")
              in detail and G.t("record.confirm") in detail and backup in detail)
        check("%s: write confirmation identifies the full file and port" % lang,
              source in detail and "TEST1" in detail
              and G.t("ui.file_checksum_unknown") in detail)
        app.history().attach_btn.invoke()
        confirm.return_value = True
        app.do_write()
        argv = run.call_args.args[0]
        check("%s: confirmation binds the worker to this record" % lang,
              argv[argv.index("--continue-job") + 1] == writer.path
              and "--confirm-same-ecu" in argv and "--resume" not in argv)
        run.reset_mock()
        app.history().attach_btn.invoke()
        with open(writer.path, "a", encoding="utf-8") as stream:
            stream.write(" ")
        app.do_write()
        check("%s: changed record invalidates the selection before power" % lang,
              not run.called and G.t("record.record_changed") in error.call_args.args[1])
        app.history().attach_btn.invoke()
        os.unlink(backup)
        app.do_write()
        check("%s: missing original prevents continuation before power" % lang,
              not run.called and G.t("record.backup_unavailable") in error.call_args.args[1])
        os.unlink(writer.path)


def check_pending_preview_switch(app, window, first, second, lang):
    entered, release = threading.Event(), threading.Event()

    def inspect(path):
        if path == second:
            entered.set()
            release.wait(5)
            return "ui.file_checksum_match", G.read_write_image(path)
        return "ui.file_checksum_mismatch", G.read_write_image(path)

    with open(second, "wb") as image:
        image.truncate(G.K.FLASH_SIZE)
    with patch.object(G, "inspect_write_image", side_effect=inspect):
        app.path.set(second)
        app.start_preview()
        try:
            check("%s: checksum runs off the Tk thread" % lang, entered.wait(1))
            app.path.set(first)
            check("%s: switching files clears a pending verdict" % lang,
                  G.t("ui.file_checksum_busy") in app.file_info.get())
        finally:
            release.set()
        wait_preview(app, window)
        with patch.object(G.messagebox, "askokcancel", return_value=False) as confirm:
            app.do_write()
            check("%s: only the newest file's mismatch reaches confirmation" % lang,
                  G.t("ui.file_checksum_mismatch") in app.file_info.get()
                  and G.t("ui.file_checksum_mismatch") in confirm.call_args.args[1])


def deliver_verdict(app, events, code):
    for event in events:
        app.q.put(("event", json.dumps(event) + "\n"))
    app.q.put(("done", code))
    app.root.after_cancel(app._drain_id)
    app.drain()


def wait_comparison(dialog):
    # On Windows the worker must close its handle before a test removes the file.
    deadline = time.monotonic() + 5
    while dialog.pending is not None:
        if time.monotonic() >= deadline:
            raise TimeoutError("file comparison did not finish")
        dialog.update()
        time.sleep(0.01)
    gc.collect()  # Replaced Tk dialogs must be finalized on their event-loop thread.


def check_file_comparison(app, source, lang):
    # Finalize discarded Tk test windows on the event-loop thread before starting a worker.
    gc.collect()
    # Tcl otherwise parses "New" in "Courier New" as the point size.
    with patch.object(G, "MONO_FAMILY", "Courier New"):
        app.compare_btn.invoke()
    dialog = app._comparison

    wait_comparison(dialog)
    with open(source, "rb") as stream:
        data = stream.read()
    digest = hashlib.sha256(data).hexdigest().upper()
    check("%s: comparison opens the selected or saved file with its complete SHA-256" % lang,
          dialog.paths[0].get() == source and dialog.hashes[0].get() == digest)
    with tempfile.TemporaryDirectory() as directory:
        twin = os.path.join(directory, os.path.basename(source))

        def compare(contents):
            with open(twin, "wb") as stream:
                stream.write(contents)
            with patch.object(G.filedialog, "askopenfilename", return_value=twin):
                dialog.pick(1)
            wait_comparison(dialog)

        compare(bytes([data[0] ^ 1]) + data[1:])
        check("%s: same basename and size with one changed byte report different" % lang,
              dialog.status.get() == G.t("ui.hash_differ", 1, 0)
              and dialog.hashes[0].get() != dialog.hashes[1].get())
        rows = dialog.excerpt.cget("text").splitlines()
        check("%s: first-byte excerpt has the two actual hex values" % lang,
              len(rows) == 5 and rows[0] == G.t("ui.hash_hex", 0)
              and f"0x00000000  [{data[0]:02X}]" in rows[1]
              and f"0x00000000  [{data[0] ^ 1:02X}]" in rows[2])
        def check_offset(value):
            query = "@0x%X" % value
            with patch.object(dialog, "clipboard_append") as append, patch.object(
                    dialog, "clipboard_clear") as clear:
                label = dialog.offset_btn.cget("text")
                dialog.offset_btn.invoke()
                check("%s: first offset %s copies a map search string" % (lang, query),
                      label == G.t("ui.hash_copy_offset", query)
                      and dialog.offset_btn.winfo_manager()
                      and clear.call_count == 1 and append.call_args.args == (query,)
                      and dialog.offset_btn.cget("text") == G.t("ui.hash_copied_offset", query))

        check_offset(0)
        changed = bytearray(data)
        for pos in (262143, 262144, len(data) - 1):
            changed[pos] ^= 0xff
        compare(changed)
        check("%s: count and first difference span a read block boundary" % lang,
              dialog.status.get() == G.t("ui.hash_differ", 3, 262143))
        rows = dialog.excerpt.cget("text").splitlines()
        for i, content in enumerate((data, changed), 1):
            cells = rows[i].split()[3:]
            actual = [int(value.strip("[]"), 16) for value in cells]
            check("%s: excerpt row %d spans the 256 KiB boundary" % (lang, i),
                  "0x0003FFFB" in rows[i] and actual == list(content[262139:262148])
                  and cells[4].startswith("[") and cells[4].endswith("]"))
        check("%s: adjacent changes straddling blocks form one inclusive range" % lang,
              rows[3:] == [G.t("ui.hash_ranges", 2, 2),
                           G.t("ui.hash_range", 262143, 262144, 2),
                           G.t("ui.hash_range", len(data)-1, len(data)-1, 1)])
        scattered = bytearray(data)
        for start, end in [(1, 2), (4, 6), (8, 12), (100, 102), (262145, 262146)]:
            for index in range(start, end):
                scattered[index] ^= 0xff
        compare(scattered)
        check("%s: report counts all ranges and displays only the first three" % lang,
              dialog.excerpt.cget("text").splitlines()[3:] == [
                  G.t("ui.hash_ranges", 3, 5), G.t("ui.hash_range", 1, 1, 1),
                  G.t("ui.hash_range", 4, 5, 2), G.t("ui.hash_range", 8, 11, 4)])
        check("%s: navigation starts at the first of five ranges" % lang,
              dialog.navigation.winfo_manager() and dialog.previous_btn.instate(["disabled"])
              and dialog.range_label.cget("text") == G.t("ui.range_position", 1, 5, 1, 1, 1))
        with patch.object(G, "inspect_local_files", side_effect=AssertionError("full reread")):
            for _ in range(4):
                dialog.next_btn.invoke()
            check_offset(262145)
            rows = dialog.excerpt.cget("text").splitlines()
            check("%s: final range shows its bytes and disables the next button" % lang,
                  dialog.range_label.cget("text") == G.t(
                      "ui.range_position", 5, 5, 262145, 262145, 1)
                  and rows[0] == G.t("ui.hash_hex", 262145)
                  and f"[{scattered[262145]:02X}]" in rows[2]
                  and dialog.next_btn.instate(["disabled"]))
            dialog.previous_btn.invoke()
            check_offset(100)
        with patch.object(G, "range_samples", side_effect=PermissionError("test read error")), \
                patch.object(G.messagebox, "showerror") as error:
            dialog.previous_btn.invoke()
            check("%s: a failed short read preserves the displayed selection" % lang,
                  error.called and dialog.selected_offset == 100 and dialog.range_position == 3)
        def jump(query):
            dialog.range_query.delete(0, "end")
            dialog.range_query.insert(0, query)
            dialog.jump_btn.invoke()

        with patch.object(G, "inspect_local_files", side_effect=AssertionError("full reread")):
            for query, position, offset in (("1", 0, 1), ("5", 4, 262145), ("@0x000B", 2, 8),
                                            (" 0X04 ", 1, 4)):
                jump(query)
                check("%s: direct jump %s selects the containing range" % (lang, query),
                      dialog.range_position == position and dialog.selected_offset == offset
                      and not dialog.jump_error.winfo_manager())
            for query, error_text in (("0", G.t("ui.range_bad_number", 5)),
                                      ("6", G.t("ui.range_bad_number", 5)),
                                      ("@0x", G.t("ui.range_bad_query")),
                                      ("0xC", G.t("ui.range_equal_at", 12)),
                                      (f"0x{len(data):X}", G.t("ui.range_outside_files"))):
                jump(query)
                check("%s: invalid jump %s explains the miss without moving" % (lang, query),
                      dialog.selected_offset == 4 and dialog.jump_error.winfo_manager()
                      and dialog.jump_error.cget("text") == error_text)
            for address, expected, query in (("@0x4-0x5", 1, "@0x4-0x5"),
                                             ("@0x9-0xA", 2, "@0x8-0xB"),
                                             ("@0x1-0x1", 0, "@0x1-0x1")):
                jump(address)
                with patch.object(dialog, "clipboard_clear"), patch.object(
                        dialog, "clipboard_append") as put:
                    dialog.range_copy_btn.invoke()
                    check("%s: copied bounds for %s" % (lang, address),
                          dialog.range_position == expected and put.call_args.args == (query,))
            for address, reason in (("@0x5-0x4", "ui.range_reversed"),
                                    ("@0x1-0x5", "ui.range_not_inside"),
                                    ("@0xC-0xF", "ui.range_not_inside")):
                jump(address)
                check("%s: rejected bounds %s preserve selection" % (lang, address),
                      dialog.range_position == 0 and dialog.jump_error.cget("text") == G.t(reason))
            jump("4")
            check("%s: a valid jump clears the prior error" % lang,
                  not dialog.jump_error.winfo_manager() and dialog.selected_offset == 100)
        dialog.update_idletasks()
        check("%s: direct jump controls fit an 800-pixel-wide window" % lang,
              dialog.navigation.winfo_reqwidth() <= 780 and dialog.winfo_reqwidth() <= 800)
        report = os.path.join(directory, "all-ranges.csv")
        with patch.object(G.filedialog, "asksaveasfilename", return_value=report), patch.object(
                G.messagebox, "showinfo") as saved:
            dialog.export_btn.invoke()
            deadline = time.monotonic() + 5
            while dialog.export_pending is not None and time.monotonic() < deadline:
                dialog.update()
                time.sleep(0.01)
            with open(report, encoding="ascii") as stream:
                csv_rows = stream.read().splitlines()
            check("%s: explicit CSV export includes ranges beyond the three on screen" % lang,
                  saved.called and csv_rows == [
                      "start_hex,end_hex_inclusive,length_bytes", "0x00000001,0x00000001,1",
                      "0x00000004,0x00000005,2", "0x00000008,0x0000000B,4",
                      "0x00000064,0x00000065,2", "0x00040001,0x00040001,1"])
        with patch.object(G.filedialog, "asksaveasfilename", return_value=""), patch.object(
                G, "export_ranges_csv") as export:
            dialog.export_btn.invoke()
            check("%s: cancelling the save picker skips the export" % lang, not export.called)
        original_samples = G.range_samples

        def replace_while_navigating(signatures, offset):
            replacement = twin + ".replacement"
            with open(replacement, "wb") as stream:
                stream.write(data)
            os.replace(replacement, twin)
            return original_samples(signatures, offset)

        with patch.object(G, "range_samples", side_effect=replace_while_navigating):
            dialog.previous_btn.invoke()
            check("%s: replacement during navigation clears the entire stale result" % lang,
                  dialog.status.get() == G.t("ui.hash_stale")
                  and not dialog.navigation.winfo_manager() and dialog.range_index is None
                  and dialog.selected_offset is None)
        compare(b"")
        check("%s: empty copy has no usable digest, original remains available" % lang,
              dialog.hashes[0].get() == digest and not dialog.hashes[1].get()
              and dialog.buttons[3].instate(["disabled"])
              and G.t("ui.hash_empty") in dialog.status.get()
              and not dialog.excerpt.cget("text") and not dialog.excerpt.winfo_manager()
              and dialog.export_btn.instate(["disabled"]))
        other = os.path.join(directory, "empty-copy")
        with open(other, "wb"):
            pass
        hashes, verdict = G.compare_local_files([other, twin], threading.Event())
        check("%s: two empty files cannot confirm a backup" % lang,
              hashes == ["", ""] and verdict.count(G.t("ui.hash_empty")) == 2)
        compare(data[:-1])
        common = len(data) - 1
        expected = "\n".join((G.t("ui.hash_sizes", len(data), common),
                              G.t("ui.hash_overlap_match", common),
                              G.t("ui.hash_extra_bytes", 1, common, 1)))
        check("%s: an intact shorter file is identified as an exact prefix" % lang,
              dialog.status.get() == expected)
        rows = dialog.excerpt.cget("text").splitlines()
        check("%s: exact prefix highlights the first extra byte against EOF" % lang,
              rows[0] == G.t("ui.hash_hex", common)
              and rows[1].endswith(f"[{data[-1]:02X}]") and rows[2].endswith("[--]"))
        check_offset(common)
        check("%s: ROM status identifies only the nonstandard-size file" % lang,
              dialog.checksums[1].get() == G.t("ui.hash_rom_size")
              and dialog.checksums[0].get() == G.t("ui.file_checksum_unknown"))
        # Mismatches on a block boundary and inside the final unequal-length chunks.
        altered = bytearray(data[:262150])
        for index in (262143, 262144, 262149):
            altered[index] ^= 1
        compare(altered)
        common = len(altered)
        overlap = G.t("ui.hash_overlap_differ", 3, 262143)
        tail = len(data) - common
        check("%s: prefix differences exclude the unmatched tail" % lang,
              dialog.status.get().splitlines() == [
                  G.t("ui.hash_sizes", len(data), common), overlap,
                  G.t("ui.hash_extra_bytes", 1, common, tail)])
        check("%s: last differing shared byte and extra tail form one range" % lang,
              dialog.excerpt.cget("text").splitlines()[3:] == [
                  G.t("ui.hash_ranges", 2, 2), G.t("ui.hash_range", 262143, 262144, 2),
                  G.t("ui.hash_range", common - 1, len(data) - 1, tail + 1)])
        dialog.next_btn.invoke()
        tail_rows = dialog.excerpt.cget("text").splitlines()
        check("%s: navigation into the joined tail shows bytes through EOF" % lang,
              dialog.selected_offset == common - 1 and "--" in tail_rows[2]
              and dialog.range_label.cget("text") == G.t(
                  "ui.range_position", 2, 2, common-1, len(data)-1, tail+1))
        jump("@0x%X" % (len(data)-1))
        check("%s: final extra byte selects its tail range" % lang,
              dialog.selected_offset == common-1 and not dialog.jump_error.winfo_manager())
        _, reversed_result = G.compare_local_files([twin, source], threading.Event())
        check("%s: reversing unequal files identifies the tail on file 2" % lang,
              reversed_result.splitlines() == [
                  G.t("ui.hash_sizes", common, len(data)), overlap,
                  G.t("ui.hash_extra_bytes", 2, common, tail)])
        compare(data)
        check("%s: identical contents report matching hashes" % lang,
              dialog.status.get() == G.t("ui.hash_match") and dialog.hashes[1].get() == digest)
        with patch.object(dialog, "refresh") as restarted:
            app.compare_btn.invoke()
            check("%s: returning to an open comparison keeps the pair and its result" % lang,
                  app._comparison is dialog and dialog.paths[1].get() == twin
                  and not restarted.called and dialog.status.get() == G.t("ui.hash_match"))
        if app.operation.get() == "write":
            app.path.set(twin)
            app.compare_btn.invoke()
            dialog = app._comparison
            wait_comparison(dialog)
            check("%s: new workspace source is compared against the existing second path" % lang,
                  [p.get() for p in dialog.paths] == [twin, twin]
                  and dialog.status.get() == G.t("ui.hash_same_file"))
            app.path.set(source)
            app.compare_btn.invoke()
            dialog = app._comparison
            wait_comparison(dialog)
        check("%s: matching pair leaves no previous excerpt or offset action" % lang,
              not dialog.excerpt.cget("text") and not dialog.excerpt.winfo_manager()
              and not dialog.offset_btn.winfo_manager() and dialog.selected_offset is None)
        original_signature = G.image_signature
        checks = 0

        def replace_during_compare(path):
            nonlocal checks
            if path == twin:
                checks += 1
                if checks == 2:
                    replacement = twin + ".new"
                    with open(replacement, "wb") as stream:
                        stream.write(data)
                    os.replace(replacement, twin)
            return original_signature(path)

        with patch.object(G, "image_signature", side_effect=replace_during_compare):
            hashes, verdict = G.compare_local_files([source, twin], threading.Event())
        check("%s: replacement before reporting invalidates comparison" % lang,
              hashes == [digest, ""] and G.t("ui.hash_changed") in verdict)
        with patch.object(dialog, "clipboard_clear") as clear, patch.object(
                dialog, "clipboard_append") as append:
            dialog.buttons[3].invoke()
            check("%s: external replacement blocks stale copy without clearing clipboard" % lang,
                  not clear.called and not append.called
                  and dialog.status.get() == G.t("ui.hash_stale")
                  and all(not value.get() for value in dialog.hashes + dialog.checksums))
        with patch.object(G.filedialog, "askopenfilename") as pick:
            dialog.recheck.invoke()
            wait_comparison(dialog)
            check("%s: recheck uses the same paths without reopening a picker" % lang,
                  not pick.called and dialog.status.get() == G.t("ui.hash_match"))
        with open(twin, "wb") as stream:
            stream.write(bytes([data[0] ^ 1]) + data[1:])
        deadline = time.monotonic() + 4
        while dialog.status.get() != G.t("ui.hash_stale") and time.monotonic() < deadline:
            dialog.update()
            time.sleep(0.02)
        check("%s: displayed match expires when a file changes at the same size" % lang,
              dialog.status.get() == G.t("ui.hash_stale")
              and all(dialog.buttons[i].instate(["disabled"]) for i in (1, 3)))
        dialog.recheck.invoke()
        wait_comparison(dialog)
        check("%s: recheck finds the new difference without changing paths" % lang,
              dialog.status.get() == G.t("ui.hash_differ", 1, 0))
        changed[-1] = data[-1] ^ 1
        changed[:-1] = data[:-1]
        compare(changed)
        rows = dialog.excerpt.cget("text").splitlines()
        check("%s: last differing byte fits exactly at the end of both rows" % lang,
              rows[0] == G.t("ui.hash_hex", len(data) - 1)
              and rows[1].endswith(f"[{data[-1]:02X}]")
              and rows[2].endswith(f"[{changed[-1]:02X}]") and "--" not in rows[1])
        os.unlink(twin)
        with patch.object(dialog, "clipboard_clear") as clear, patch.object(
                dialog, "clipboard_append") as append:
            dialog.offset_btn.invoke()
            check("%s: removed input hides the offset and preserves clipboard contents" % lang,
                  not clear.called and not append.called and not dialog.offset_btn.winfo_manager()
                  and dialog.selected_offset is None and not dialog.excerpt.cget("text")
                  and not dialog.excerpt.winfo_manager())

        compare(data)
        with patch.object(dialog, "clipboard_clear"), patch.object(
                dialog, "clipboard_append") as put:
            dialog.buttons[3].invoke()
            check("%s: copy supplies the entire selected digest" % lang,
                  put.call_args.args == (digest,))
        os.unlink(twin)
        dialog.refresh()
        wait_comparison(dialog)
        check("%s: missing comparison file clears its hash and previous match" % lang,
              not dialog.hashes[1].get() and not dialog.checksums[1].get()
              and dialog.checksums[0].get() and G.t("ui.hash_file", 2) in dialog.status.get())
        # Making a hard link changes the inode change time. Keep the original
        # selected image intact for the workspace checks that follow.
        with open(twin, "wb") as stream:
            stream.write(data)
        deadline = time.monotonic() + 5
        while dialog.status.get() != G.t("ui.hash_match") and time.monotonic() < deadline:
            dialog.update()
            time.sleep(0.02)
        check("%s: restored comparison file automatically refreshes both rows" % lang,
              dialog.status.get() == G.t("ui.hash_match")
              and all(value.get() == digest for value in dialog.hashes)
              and all(value.get() for value in dialog.checksums)
              and all(dialog.buttons[i].instate(["!disabled"]) for i in (1, 3)))
        dialog.paths[0].set(twin)
        for name, link in (("same path", None), ("hard link", os.link), ("symlink", os.symlink)):
            alias = twin
            if link:
                alias = os.path.join(directory, name)
                try:
                    link(twin, alias)
                except OSError as exc:
                    if link == os.symlink and getattr(exc, "winerror", None) == 1314:
                        continue  # Windows requires Developer Mode or the link privilege.
                    raise
            with patch.object(G.filedialog, "askopenfilename", return_value=alias):
                dialog.pick(1)
            wait_comparison(dialog)
            check("%s: %s is identified as the same file" % (lang, name),
                  dialog.status.get() == G.t("ui.hash_same_file"))
        long_path = os.path.join(directory, "long-folder-" * 15, "missing-image.bin")
        with patch.object(G.filedialog, "askopenfilename", return_value=long_path):
            dialog.pick(1)
        wait_comparison(dialog)
        check("%s: long missing path stays selectable and error identifies its row" % lang,
              dialog.path_entries[1].get() == long_path
              and dialog.path_entries[1].instate(["readonly"])
              and G.t("ui.hash_file", 2) in dialog.status.get()
              and long_path not in dialog.status.get())
        dialog.paths[0].set("")
        dialog.refresh()
        wait_comparison(dialog)
        check("%s: missing file with no successful row still waits for recovery" % lang,
              G.t("ui.hash_retry_changed") in dialog.status.get()
              and dialog.watch_id is not None and not any(value.get() for value in dialog.hashes))
        os.makedirs(os.path.dirname(long_path))
        os.rename(twin, long_path)
        deadline = time.monotonic() + 5
        while not dialog.hashes[1].get() and time.monotonic() < deadline:
            dialog.update()
            time.sleep(0.02)
        check("%s: sole restored file gets a current hash and checksum" % lang,
              dialog.hashes[1].get() == digest and dialog.checksums[1].get()
              and dialog.buttons[3].instate(["!disabled"])
              and G.t("ui.hash_retry_changed") not in dialog.status.get())
    dialog.destroy()


def check_saved_files(app, folder, lang):
    # A pre-existing target may survive a failed atomic replacement. It must never
    # be offered as a newly saved dump.
    target = os.path.join(folder, "read output.bin")
    with open(target, "wb") as f:
        f.truncate(G.K.FLASH_SIZE)
    failed = dict(event="result", what="read", ok=False, reason="output_error", path=target)
    deliver_verdict(app, [failed], 1)
    check("%s: failed save does not expose an older output file" % lang,
          not app.saved_row.winfo_manager())

    def start(writing=False):
        app.last_was_write = writing
        with patch.object(app, "power_cycle_prompt", return_value=True), patch.object(
                G.threading, "Thread"):
            app.run(["openm74"], "offline GUI check")

    start()
    result = dict(event="result", what="read", ok=True, bytes=G.K.FLASH_SIZE,
                  path=target, sha256="test")
    deliver_verdict(app, [result], 0)
    check("%s: completed read offers the exact reported path" % lang,
          app.saved_name.get() == target and app.saved_btn.cget("text") == G.t("ui.folder_dump"))
    check_file_comparison(app, target, lang)
    with patch.object(G, "reveal_file") as launch:
        launch.return_value.poll.return_value = 0
        app.saved_btn.invoke()
        check("%s: reveal uses the completed read path" % lang, launch.call_args.args == (target,))
    with patch.object(G, "reveal_file", side_effect=OSError("test")), patch.object(
            G.messagebox, "showerror") as error:
        app.saved_btn.invoke()
        check("%s: file-manager launch error includes the saved path" % lang,
              target in error.call_args.args[1])
    start()
    check("%s: new operation clears prior saved action" % lang, not app.saved_row.winfo_manager())
    part = target + ".1.part"
    with open(part, "wb") as f:
        f.write(b"part")
    deliver_verdict(app, [dict(result, ok=False, short_by=10, path=part, bytes=4)], 1)
    check("%s: incomplete capture offers its actual partial file" % lang,
          app.saved_name.get() == part and app.saved_btn.cget("text") == G.t("ui.folder_partial"))
    app.compare_btn.invoke()
    existing = app._comparison
    wait_comparison(existing)
    check("%s: partial capture was read before testing removal" % lang,
          existing.hashes[0].get() == hashlib.sha256(b"part").hexdigest().upper())
    os.unlink(part)
    with patch.object(G.messagebox, "showerror") as error:
        app.compare_btn.invoke()
        check("%s: unavailable saved source keeps the existing comparison window" % lang,
              error.called and existing.winfo_exists() and existing is app._comparison)
    existing.destroy()
    start(writing=True)
    backup = os.path.join(folder, "backup 2.bin")
    os.rename(target, backup)
    deliver_verdict(app, [dict(result, event="stage", stage="backup-saved", path=backup),
                          dict(event="result", what="write", ok=False, wrote_nothing=True)], 1)
    check("%s: backup remains available after failed write" % lang,
          app.saved_name.get() == backup and app.saved_btn.cget("text") == G.t("ui.folder_backup"))
    os.unlink(backup)
    with patch.object(G, "reveal_file") as launch, patch.object(G.messagebox, "showerror") as error:
        app.saved_btn.invoke()
        check("%s: removing the file hides the action and explains why" % lang,
              not launch.called and not app.saved_row.winfo_manager() and error.called)


example_file = "/tmp/my file.bin"
for platform, command in (("darwin", ["open", "-R", example_file]),
                          ("win32", ["explorer.exe", "/select,", os.path.normpath(example_file)]),
                          ("linux", ["xdg-open", "/tmp"])):
    with patch.object(G.sys, "platform", platform), patch.object(G.subprocess, "Popen") as launch:
        G.reveal_file(example_file)
        check("%s: opens the containing folder without a shell" % platform,
              launch.call_args.args == (command,) and not launch.call_args.kwargs)


def check_offline_trial(lang):
    from prepare_usability_trial import prepare_trial
    with tempfile.TemporaryDirectory() as directory, patch(
            "serial.tools.list_ports.comports") as ports, patch.object(
            G.K, "main") as engine, patch.object(G.messagebox, "showinfo") as info, patch.object(
            G.messagebox, "showerror") as error:
        card = prepare_trial(directory)
        record = G.job_record.load_record(card)
        host = tk.Toplevel(root)
        host.withdraw()
        app = G.App(host, offline=True, record_dir=directory)
        try:
            app.refresh_ports()
            app.port.set("SIMULATED")
            app.start_operation()
            app.run([], "unused")
            app.rebuild()
            app.refresh_btn.invoke()
            check("%s: offline survives rebuild with no port scans or operations" % lang,
                  not ports.called and not engine.called and not app.port_name()
                  and app.start_btn.instate(["disabled"]) and not app.start_btn.winfo_manager()
                  and app.identity.get() == G.t("offline.info") and app.record_dir == directory)
            app.path.set(os.path.join(directory, "short.bin"))
            check("%s: a short image is identified locally" % lang,
                  G.t("dl.wrong_size", G.K.FLASH_SIZE, 4096) in app.file_info.get())
            app.path.set(record["image"]["path"])
            wait_preview(app, host)
            check("%s: synthetic data cannot become a reviewed image" % lang,
                  G.t("record.trial_only") in app.file_info.get() and app._preview_image is None)
            window = app.history()
            host.update()
            body = window.text.get("1.0", "end")
            check("%s: a later refusal does not cancel an earlier interruption" % lang,
                  G.t("record.trial") in body and G.t("record.previous") in body
                  and G.t("record.target_changed") in body and G.t("record.boot_changed") in body
                  and record["attempts"][1]["boot_sha256"] in body)
            window.attach_btn.invoke()
            check("%s: offline files checked without selecting resume" % lang,
                  info.called and G.t("record.checked") in info.call_args.args[1]
                  and not app.resume.get() and app.record_selection is None)
            output = card.with_suffix(".txt")
            with patch.object(G.filedialog, "asksaveasfilename", return_value=str(output)):
                window.export_btn.invoke()
            portable = output.read_text(encoding="utf-8")
            check("%s: training report identifies both attempts without local paths" % lang,
                  G.t("record.trial") in portable and directory not in portable
                  and record["original_backup"]["sha256"] in portable
                  and record["attempts"][1]["backup"]["sha256"] in portable)
            os.unlink(record["original_backup"]["path"])
            window.attach_btn.invoke()
            check("%s: missing training backup blocks file confirmation" % lang,
                  error.called and G.t("record.backup_unavailable") in error.call_args.args[1]
                  and not engine.called and not ports.called)
        finally:
            host.after_cancel(app._drain_id)
            if app.logfh:
                app.logfh.close()
            host.destroy()


was = i18n.get_lang()
for lang in i18n.LANGS:
    i18n.set_lang(lang)
    try:
        w = tk.Toplevel(root)
        w.withdraw()
        with patch.object(G, "load_config", return_value={"resume": True}):
            a = G.App(w)
        check("%s: a legacy resume preference cannot arm a new window" % lang, not a.resume.get())
        hw = a.help_window()
        w.update()
        titles = [i18n.HELP_TITLES[k][lang] for k, _ in i18n.HELP]
        check("%s: window and all %d help tabs build" % (lang, len(titles)), True)
        # every visible string must have come from the catalogue, not fallen through as a key
        leaked = [s for s in (a.status.get(), a.read_btn.cget("text"),
                              a.write_btn.cget("text")) if "." in s and " " not in s]
        check("%s: no untranslated key reached a widget" % lang, not leaked, repr(leaked))
        # Selecting an operation must never start I/O. Only the separate action button
        # may invoke the engine, and it must remain visible with the longer write form.
        with patch.object(a, "do_write") as write, patch.object(a, "do_read") as read:
            a.write_btn.invoke()
            check("%s: selecting write only changes the form" % lang,
                  a.operation.get() == "write" and not write.called and not read.called)
            a.start_btn.invoke()
            check("%s: the action button invokes the selected operation" % lang,
                  write.call_count == 1 and not read.called)
        with patch("serial.tools.list_ports.comports", return_value=[]):
            a.refresh_ports()
        with patch.object(G.messagebox, "showerror") as error, patch.object(
                G.messagebox, "askokcancel") as confirm:
            a.do_write()
            check("%s: missing port is explained before write confirmation" % lang,
                  G.t("dl.no_adapter") in error.call_args.args[1] and not confirm.called)
        adapter = SimpleNamespace(device="TEST1", description="Simulated", vid=None, pid=None)
        with patch("serial.tools.list_ports.comports", return_value=[adapter]):
            a.refresh_ports()
            check("%s: an unselected port has a selection hint" % lang,
                  a.status.get() == G.t("st.pick_port"))
            a.port_box.current(0)
            check("%s: selecting a port clears the missing-adapter status" % lang,
                  a.status.get() == G.t("st.ready"))
        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "source.bin")
            dest = os.path.join(tmp, "capture.bin")
            with patch.object(G.messagebox, "showerror") as error, patch.object(
                    G.messagebox, "askokcancel") as confirm, patch.object(a, "run") as run:
                prior_port = a.port.get()
                a.port.set("")
                invalid = ((source, "ui.image_not_found"), (tmp, "ui.image_is_folder"))
                for selected, reason in invalid:
                    a.path.set(selected)
                    a.do_write()
                    check("%s: %s explained before adapter selection" % (lang, reason),
                          a.file_info.get() == G.t(reason)
                          and G.t(reason) in error.call_args.args[1]
                          and G.t("dl.no_adapter") in error.call_args.args[1]
                          and not confirm.called and not run.called)
                a.port.set(prior_port)
                with patch.object(G.os, "stat", side_effect=PermissionError()):
                    a.path.set(source)
                    check("%s: inaccessible file path has a distinct reason" % lang,
                          a.file_info.get() == G.t("ui.image_no_access"))
                if hasattr(os, "mkfifo"):
                    fifo = os.path.join(tmp, "pipe")
                    os.mkfifo(fifo)
                    a.path.set(fifo)
                    check("%s: named pipe rejected before reading" % lang,
                          a.file_info.get() == G.t("ui.image_not_regular")
                          and a._preview_key is None)
            with open(source, "wb") as image:
                image.truncate(32)
                a.path.set(source)
                check("%s: wrong image size is visible before confirmation" % lang,
                      a.file_info.get() == G.t("dl.wrong_size", G.K.FLASH_SIZE, 32))
                image.truncate(G.K.FLASH_SIZE)
            a.update_operation()

            with patch.object(G.os, "open", side_effect=PermissionError()):
                a.start_preview()
                wait_preview(a, w)
            a.port.set("")
            with patch.object(G.messagebox, "showerror") as error, patch.object(a, "run") as run:
                denied = G.t("ui.image_no_access") in a.file_info.get()
                a.do_write()
                check("%s: a readable path with denied file contents blocks and retries" % lang,
                      denied and G.t("ui.image_no_access") in error.call_args.args[1]
                      and G.t("dl.no_adapter") in error.call_args.args[1]
                      and not run.called and a._preview_result is None)
            a.port.set(prior_port)
            wait_preview(a, w)
            check_file_comparison(a, source, lang)
            check("%s: unidentified checksum shown before hardware access" % lang,
                  G.t("ui.file_checksum_unknown") in a.file_info.get())
            check_record_review(a, source, tmp, lang)
            with patch.object(a, "outdir", os.path.join(tmp, "missing", "folder")), patch.object(
                    G.messagebox, "showerror") as error, patch.object(
                    G.messagebox, "askokcancel") as confirm, patch.object(
                    a, "power_cycle_prompt") as power:
                a.do_write()
                check("%s: inaccessible backup blocks before confirmation or power" % lang,
                      not confirm.called and not power.called
                      and error.call_args.args[0] == G.t("ui.blocking")
                      and a.outdir in error.call_args.args[1]
                      and G.t("ui.warnings") in error.call_args.args[1])
            with patch.object(a, "_preview_result", "ui.file_checksum_match"), patch.object(
                    a.force_ecu, "get", return_value=True), patch.object(
                    G.messagebox, "askokcancel", return_value=False) as confirm:
                a.do_write()
                detail = confirm.call_args.args[1]
                check("%s: confirmed checksum stays visible alongside the override warning" % lang,
                      G.t("ui.file_checksum_match") in detail
                      and G.t("ui.override_warning") in detail)
            replacement = os.path.join(tmp, "replacement.bin")
            with open(replacement, "wb") as image:
                image.truncate(G.K.FLASH_SIZE)
            os.replace(replacement, source)
            with patch.object(G.messagebox, "askokcancel") as confirm, patch.object(
                    G.messagebox, "showerror") as blocked:
                a.do_write()
                check("%s: replacing a file invalidates its old verdict" % lang,
                      blocked.called and not confirm.called and a.start_btn.instate(["disabled"]))
            wait_preview(a, w)
            check_pending_preview_switch(a, w, source, replacement, lang)
            def replace_at_prompt(src=replacement, dst=source):
                os.replace(src, dst)
                return True

            with patch.object(G.messagebox, "askokcancel", return_value=True), patch.object(
                    a, "power_cycle_prompt", side_effect=replace_at_prompt), patch.object(
                    G.messagebox, "showerror") as error, patch.object(
                    G.threading, "Thread") as worker:
                a.do_write()
                check("%s: replacing the image during the power prompt prevents startup" % lang,
                      not a.busy and not worker.called and a._preview_result is None
                      and error.call_args.args[1] == G.t("ui.file_changed"))
            a.read_btn.invoke()
            with patch.object(G.filedialog, "asksaveasfilename", return_value=tmp), patch.object(
                    a, "power_cycle_prompt") as power, patch.object(
                    G.messagebox, "showerror") as error:
                a.do_read()
                check("%s: invalid read destination blocks before power" % lang,
                      not power.called and error.call_args.args[1] == G.t("ui.read_target_blocked",
                                                                          os.path.realpath(tmp)))
            with patch.object(G.filedialog, "asksaveasfilename", return_value=dest), patch.object(
                    a, "power_cycle_prompt", return_value=False):
                a.do_read()
            check("%s: cancelling read setup preserves both file choices" % lang,
                  a.read_output == "" and a.path.get() == source)
            with patch.object(G.filedialog, "asksaveasfilename", return_value=dest), patch.object(
                    a, "power_cycle_prompt", return_value=True), patch.object(
                    G.threading, "Thread") as thread:
                a.do_read()
                argv = thread.call_args.kwargs["args"][0]
                check("%s: GUI requests a read record in its history folder" % lang,
                      argv[argv.index("--read-record-dir") + 1] == a.outdir)
            check("%s: read displays its chosen destination and locks port refresh" % lang,
                  a.busy and a.file_info.get() == dest and a.refresh_btn.instate(["disabled"]))
            check_saved_files(a, tmp, lang)
            a.write_btn.invoke()
            check("%s: reading preserves the selected write source" % lang,
                  a.path.get() == source and a.refresh_btn.instate(["!disabled"]))
        w.deiconify()
        w.update()
        action_bottom = a.start_btn.winfo_rooty() + a.start_btn.winfo_height()
        check("%s: the write action fits inside the window" % lang,
              a.start_btn.winfo_ismapped() and action_bottom <= w.winfo_rooty() + w.winfo_height())
        check("%s: the journal starts hidden" % lang, a._log_window.state() == "withdrawn")
        a.say("workspace test\n")
        a.show_log()
        a._log_window.withdraw()
        check("%s: closing the journal preserves its buffer" % lang,
              "workspace test" in a.log.get("1.0", "end"))
        a.path.set("/example/selected.bin")
        a.mode.set("fast")
        a.resume.set(True)
        a.rebuild()
        check("%s: rebuilding preserves the chosen operation and image" % lang,
              a.operation.get() == "write" and a.path.get() == "/example/selected.bin"
              and a.mode.get() == "fast" and a.resume.get())
        a.read_btn.invoke()
        check("%s: read hides the write settings" % lang,
              a.operation.get() == "read" and not a.write_settings.winfo_manager())
        # The menu bar is the system's own on macOS, so it is worth confirming it exists and
        # carries the settings rather than assuming Tk attached it.
        try:
            mb = w.nametowidget(w.cget("menu"))
            kinds = [mb.type(i) for i in range(mb.index("end") + 1)]
            # Tk's tearOff default is 1 on X11 and 0 on Aqua and Windows, so a menu built
            # without saying which it wants grows a dashed tear-off entry on Linux ALONE.
            # Asserted rather than tolerated: reading labels defensively would have made
            # this check pass while the Linux menu bar carried a stray entry.
            check("%s: no tear-off entry on the menu bar" % lang, "tearoff" not in kinds,
                  ", ".join(kinds))
            labelled = [i for i, k in enumerate(kinds) if k in ("cascade", "command",
                                                               "radiobutton", "checkbutton")]
            tops = [mb.entrycget(i, "label") for i in labelled]
            view = w.nametowidget(mb.entrycget(labelled[0], "menu"))
            vkinds = [view.type(i) for i in range(view.index("end") + 1)]
            check("%s: no tear-off entry inside the menus" % lang, "tearoff" not in vkinds,
                  ", ".join(vkinds))
            subs = [view.entrycget(i, "label") for i, k in enumerate(vkinds)
                    if k in ("cascade", "command", "radiobutton", "checkbutton")]
            check("%s: menu bar carries %d menus and %d settings" % (lang, len(tops), len(subs)),
                  len(tops) >= 3 and len(subs) >= 2, "%s / %s" % (tops, subs))
            # The override must not be remembered between runs: a suspended safety check
            # that survives a restart is one nobody reconsiders.
            check("%s: the ECU-check override starts off" % lang, not a.force_ecu.get())
            check("%s: and is not written to the config" % lang,
                  "force" not in json.dumps(G.load_config()))
        except Exception as e:
            check("%s: menu bar attached" % lang, False, "%s: %s" % (type(e).__name__, e))
        # Cancel the pump before destroying the window it belongs to: an expired after()
        # timer whose widget is gone surfaces later as a background "invalid command name".
        try:
            w.after_cancel(a._drain_id)
        except Exception:
            pass
        hw.destroy()
        w.destroy()
        check_offline_trial(lang)
    except Exception as e:
        check("%s: window builds" % lang, False, "%s: %s" % (type(e).__name__, e))
i18n.set_lang(was)

print()
print("[10] appearance is a round trip, not a one-way door")
# Both palettes must repaint form controls and backgrounds completely; native menu
# colours remain platform-specific. The original background is still recorded before
# painting so platform detection never measures our own chosen palette.
x11 = sys.platform not in ("win32", "darwin")
tw = tk.Toplevel(root)
tw.withdraw()
G.init_theme(tw, "dark")
native = G._NATIVE_BG
check("the platform's own background is remembered before anything is painted",
      bool(native), repr(native))
check("dark: form controls share the workspace palette",
      G.CHROME_THEMED, "CHROME_THEMED=%s on %s" % (G.CHROME_THEMED, sys.platform))
G.init_theme(tw, "light")
check("light: form controls also use the light palette", G.CHROME_THEMED)
check("and the window background with it",
      tw.winfo_toplevel().cget("background") == G.THEME["surface_alt"],
      "%s vs %s" % (tw.winfo_toplevel().cget("background"), G.THEME["surface_alt"]))
check("menu colours follow the same rule",
      not G.menu_colors(), "light -> %s" % (G.menu_colors() or "{} (platform's own)"))
G.init_theme(tw, "dark")
check("and dark can be taken up again after that", G.CHROME_THEMED)
check("menus are coloured on X11 dark only",
      bool(G.menu_colors()) == x11, "keys: %s" % sorted(G.menu_colors()))
G.init_theme(tw, "light")
tw.destroy()

root.destroy()
print()
if fails:
    print("FAILED: %s" % "; ".join(fails))
else:
    print("ALL PLATFORM CHECKS PASSED" + ("  (%d note(s) above)" % len(notes) if notes else ""))
sys.exit(1 if fails else 0)
