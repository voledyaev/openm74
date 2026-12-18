#!/usr/bin/env python3
"""Tk workspace for K-line operations, offline comparisons and job history.

Deliberately Tkinter and nothing else.  This is shipped to people who are right to be
suspicious of downloaded chip-tuning binaries, so the dependency surface stays at
"Python's own standard library plus pyserial" -- small enough that anyone can read it,
and small enough that building your own copy is a one-liner instead of a project.

For ECU operations the GUI runs klinebsl.main() on a worker with a fresh Session.
The session carries the reviewed image and reports structured events to the Tk thread.
Local comparisons and history review work without opening a serial port.
"""
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib, io, json, os, queue, shutil, stat, struct, subprocess, sys, tempfile, threading

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, font as tkfont

from . import klinebsl as K
from . import checksum, i18n, job_record, job_report
from .record_window import RecordWindow, checked_record
from .i18n import t

# Resolved once a root exists.  Hard-coding "Segoe UI"/"Consolas" would look wrong and
# measure wrong off Windows -- and the connector diagram is laid out in pixels, so a
# substituted font with different metrics can push text out of its cells.  Tk's named
# fonts already point at whatever each platform considers its UI and fixed-width face.
UI_FAMILY = "TkDefaultFont"
MONO_FAMILY = "TkFixedFont"


# On X11 the named fonts point at the ancient X core aliases, which is not a cosmetic
# problem: rendered in a container they gave spaced-out bitmap Cyrillic, and an em dash or an
# ellipsis -- both of which this interface uses -- came out as replacement blobs, so English
# buttons read "Save to file®f".  They also measure very wide, which pushed the measured
# window out to 1300 px.  So on X11 we ASK for a real family and only fall back to the named
# font if none is installed.  macOS and Windows already point their named fonts at the right
# place and are left alone.
X11_UI_FAMILIES = ("DejaVu Sans", "Noto Sans", "Liberation Sans", "FreeSans", "Arial")
X11_MONO_FAMILIES = ("DejaVu Sans Mono", "Noto Sans Mono", "Liberation Mono",
                     "FreeMono", "Courier New")


def init_fonts():
    global UI_FAMILY, MONO_FAMILY
    try:
        UI_FAMILY = tkfont.nametofont("TkDefaultFont").cget("family")
        MONO_FAMILY = tkfont.nametofont("TkFixedFont").cget("family")
    except Exception:
        UI_FAMILY, MONO_FAMILY = "Helvetica", "Courier"
    if sys.platform in ("win32", "darwin"):
        return
    try:
        have = set(tkfont.families())
    except Exception:
        return
    for want, families in ((0, X11_UI_FAMILIES), (1, X11_MONO_FAMILIES)):
        for fam in families:
            if fam in have:
                if want == 0:
                    UI_FAMILY = fam
                else:
                    MONO_FAMILY = fam
                break


WHEEL_STEP_PX = 40                  # one wheel notch, in pixels of view movement


def bind_scroll(widget, scroll):
    """Wire every way this platform reports a scroll gesture to `scroll(pixels)`.

    Three mechanisms, and the one a Mac trackpad uses is the one easiest to forget:

      * ``<MouseWheel>``     Windows and macOS wheels.  The delta magnitudes differ wildly
                             between the two, so only the sign is trusted.
      * ``<Button-4/5>``     X11 wheels, which carry no delta at all -- the button number
                             *is* the direction.
      * ``<TouchpadScroll>`` Tk 8.7+/9 on macOS and Windows, and the ONLY event a
                             two-finger trackpad gesture produces.

    That last one is why the log scrolled by trackpad and these panels did not: Tk's own
    Text class binds <TouchpadScroll>, but the Canvas class binds no scroll events
    whatsoever, so a canvas gets precisely what we bind to it and nothing more.  Binding
    only <MouseWheel> therefore works perfectly with a mouse and is completely dead under
    the fingers of anyone on a laptop.
    """
    def on_wheel(e):
        scroll(-WHEEL_STEP_PX if e.delta > 0 else WHEEL_STEP_PX)
        return "break"

    def on_button(e):
        scroll(-WHEEL_STEP_PX if e.num == 4 else WHEEL_STEP_PX)
        return "break"

    def on_touchpad(e):
        # %D packs both axes into one integer; Tk ships the unpacker because the packing is
        # a platform detail.  Sign convention copied from Tk's own Text binding, which
        # scrolls by -deltaY, so a gesture goes the way the content should go.
        try:
            _, dy = widget.tk.call("tk::PreciseScrollDeltas", e.delta)   # horizontal unused
            dy = int(dy)
        except Exception:
            dy = -1 if e.delta < 0 else 1
        if dy:
            scroll(-dy)
        return "break"

    def wire(w):
        w.bind("<MouseWheel>", on_wheel)
        w.bind("<Button-4>", on_button)
        w.bind("<Button-5>", on_button)
        try:
            w.bind("<TouchpadScroll>", on_touchpad)
        except tk.TclError:
            pass                        # Tk 8.6 and older do not know the event at all
        for child in w.winfo_children():
            wire(child)

    wire(widget)


def _channel(v):
    """One sRGB channel, linearised the way the contrast standard defines it."""
    v = v / 65535.0
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def luminance(widget, colour):
    """Relative luminance of a Tk colour -- a name, a system colour, or #rrggbb."""
    r, g, b = widget.winfo_rgb(colour)
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def contrast(widget, a, b):
    """Contrast ratio between two Tk colours, 1.0 (identical) to 21.0 (black on white).

    Gamma-corrected on purpose: a naive average makes mid greys look far worse than they
    are and buries the real failures in false alarms.  4.5 is the usual floor for body
    text, 3.0 for large text."""
    la, lb = luminance(widget, a) + 0.05, luminance(widget, b) + 0.05
    return max(la, lb) / min(la, lb)


_NATIVE_BG = None


def native_bg(widget):
    """The background the PLATFORM chose, captured before we ever repaint anything.

    Read once and remembered, and that is not an optimisation.  On X11 this program paints
    the chrome itself when a dark palette is asked for (style_chrome below), so asking the
    toplevel afterwards returns our own colour -- and detection built on that answers "the
    desktop is dark" because we made it dark.  Switching back to Light would then find a
    dark window and stay dark, which is a setting that cannot be undone."""
    global _NATIVE_BG
    if _NATIVE_BG is None:
        try:
            _NATIVE_BG = widget.winfo_toplevel().cget("background")
        except Exception:
            return None
    return _NATIVE_BG


def dark_theme(widget):
    """Is the system appearance dark?  Asked of Tk, not of the OS.

    The point is not what macOS thinks -- it is what colour Tk is actually going to paint
    a default widget, which is the thing our own hard-coded colours have to survive next to.
    """
    try:
        return luminance(widget, native_bg(widget)) < 0.18
    except Exception:
        return False


# Tk reports Control as state bit 2 on every platform.  On macOS the key a person will
# actually press to copy is Command, which arrives as Mod1 -- bit 3 -- instead, so a
# handler that only looks for Control makes the log unselectable by keyboard on the one
# platform where Ctrl+C is not the shortcut.  Verified by generating the event rather
# than trusting the documentation: see tools/check_gui_platform.py.
COPY_MODS = 0x4 | (0x8 if sys.platform == "darwin" else 0)


def app_dir():
    """Where the application itself lives, so its files can be kept beside it.

    Three platform facts shape this, and getting any of them wrong puts a user's backup
    somewhere they will never find it:

      * **A macOS .app is a signed directory.** Writing inside the bundle invalidates the
        signature this project applies -- and an invalid signature on Apple Silicon is not a
        warning, it will not launch.  So the answer is the folder CONTAINING the .app, never
        `Contents/MacOS` where the executable actually sits.
      * **macOS may run the app from a copy.** A quarantined bundle opened from Finder can be
        "app translocated": executed from a randomised read-only path that vanishes
        afterwards.  Files written next to it would disappear with it, so that case is
        detected and refused rather than silently honoured.
      * **Not frozen means not installed.** Running from source, `sys.executable` is the
        Python interpreter, which is nobody's idea of "next to the program".  The working
        directory is what a person means then.
    """
    if not getattr(sys, "frozen", False):
        return os.getcwd()
    exe = os.path.abspath(sys.executable)
    if "/AppTranslocation/" in exe:
        return None                      # a disposable copy; anything written here is lost
    i = exe.find(".app" + os.sep + "Contents" + os.sep + "MacOS" + os.sep)
    if i >= 0:
        return os.path.dirname(exe[:i + 4])          # the folder holding the .app
    return os.path.dirname(exe)


def data_dir():
    """Where logs, backups and settings go: beside the application when that is possible.

    Falls back rather than failing, because "beside the application" is not always writable:
    Program Files and /Applications are not, and a translocated bundle is not even permanent.
    The GUI prints the resolved path on startup precisely so this is never a guess."""
    env = os.environ.get("OPENM74_DIR")
    if env:
        return writable_dir(os.path.expanduser(env))
    return writable_dir(app_dir(), os.getcwd())


def writable_dir(*candidates):
    """The first of `candidates` we can actually create a file in.

    A bundled GUI launched from a desktop -- Finder, a dock icon -- starts with its
    working directory at the filesystem ROOT, not next to the application.  Anything
    built from getcwd() therefore fails: the log silently goes nowhere and, worse, the
    pre-flight backup cannot be written, so a write is refused outright.  Running the
    same code from a terminal never shows this, which is exactly why it survived until
    there was a bundle to launch.

    Falls back to the home directory, which is writable on every platform this runs on."""
    home = os.path.expanduser("~")
    for d in list(candidates) + [home]:
        if not d:
            continue
        try:
            with tempfile.NamedTemporaryFile(dir=d, prefix=".openm74-probe-"):
                pass
            return d
        except Exception:
            continue
    return home


# Shown in the picker in their OWN language, never translated.  Someone hunting for their
# language in a window they cannot read is looking for the word they recognise.
LANG_NAMES = {"ru": u"Русский", "en": u"English"}
CONFIG_NAME = "openm74.json"


def load_config():
    """Remembered preferences.  Absent, unreadable or corrupt all mean the same: defaults."""
    try:
        with io.open(os.path.join(data_dir(), CONFIG_NAME), encoding="utf-8") as f:
            cfg = json.load(f)
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def save_config(**kw):
    """Merge and write.  A preference that cannot be stored must never stop the tool."""
    cfg = load_config()
    cfg.update(kw)
    try:
        with io.open(os.path.join(data_dir(), CONFIG_NAME), "w", encoding="utf-8") as f:
            f.write(json.dumps(cfg, ensure_ascii=False, indent=2))
    except Exception:
        pass

# The streaming read runs at the handshake rate; 19200 measured clean here and the ROM's
# own speed detection starts missing above it.
READ_BAUD = 19200

# ---------------------------------------------------------------------------
# PALETTE
#
# The diagram is drawn, not written out as monospace text: a text table reads as a console
# window inside a desktop app, and this is the one screen someone will have open with a probe
# in their hand.  Canvas keeps it dependency-free -- no image files to ship -- and it stays
# sharp at any scaling.  Colour carries the meaning, so the meaning has to survive the theme.
#
# TWO COMPLETE PALETTES, not one palette plus adjustments.  The first attempt pinned the
# drawing to a white "printed sheet" in both appearances, and it was wrong twice over: a white
# card in a dark window is a glaring hole with a visible seam where it meets the pane below
# it, and the ONLY reason it was pinned white in the first place is that #2c3e50 for ground
# would otherwise be invisible.  That is not a reason to keep a white card -- it is the
# requirement to give every semantic colour a second value.  So each one has a light variant
# chosen against a light surface and a dark variant chosen against a dark one, and the
# identities are preserved across both: power is red, ground is the neutral one, the
# apply-BEFORE-power instruction is amber, signal is blue, and CAN is deliberately muted
# because this tool never speaks it.
#
# Dark mode is NOT black.  The system's own text background is near-#1e1e1e, which reads as a
# hole rather than a surface; these panes sit a few steps up from it, slightly blue, the way
# an elevated surface should.  And the diagram shares the pane's exact background, which is
# what removes the seam: there is no card any more, just a drawing on the page.
#
# Every value below is checked by tools/check_gui_platform.py -- for BOTH themes at once,
# regardless of which one the machine running the check happens to be in, because these are
# explicit colours and contrast is arithmetic.  Nothing here is "looks about right".
THEMES = {
    "light": dict(
        surface="#ffffff", surface_alt="#f4f7f9", surface_head="#eaeef2",
        ink="#1b1f24", ink_soft="#525c65", ink_faint="#69737c",
        rule="#e3e8ec", edge="#c6ced7", pin_off="#262b31", on_chip="#ffffff",
        warn="#a92e21",
        # The enable amber carries white pin labels and also labels alternating table rows.
        # Keep the hue visibly distinct from power red while both uses clear 4.5:1.
        pwr="#b32a1e", gnd="#2c3e50", ena="#9d6200", sig="#1a5f9c", mut="#666e77",
    ),
    "dark": dict(
        surface="#252a31", surface_alt="#2b3138", surface_head="#323944",
        ink="#e8eaed", ink_soft="#a9b2bb", ink_faint="#8e98a3",
        rule="#343b45", edge="#4a5360", pin_off="#3f4854", on_chip="#191c21",
        warn="#ff9a90",
        # Attention is driven by saturation and filled area, NOT by contrast, which is why
        # the same token needs opposite treatment in the two themes.  On a light sheet the
        # near-black navy for ground reads as structural and stays out of the way even though
        # it has the HIGHEST contrast of any colour here.  On a dark surface the first attempt
        # gave ground a near-white value: every contrast check passed, and the drawing was
        # still wrong -- three big pale chips became the loudest thing on screen and pulled
        # the eye off the power pins.  Contrast is a floor; the ranking has to be chosen.
        # Wanted, loudest first: enable (the order that decides whether the ECU answers at
        # all), then power and signal, then ground, and CAN last because this tool never
        # speaks it.  Ground stays blue-tinted so it reads apart from CAN's neutral grey.
        pwr="#ff7063", gnd="#8c9bad", ena="#f0a83c", sig="#5eabf0", mut="#939ba3",
    ),
}
# Resolved once a root exists -- see init_theme().  Light is the safe default: if detection
# ever fails, a light palette on an unexpectedly dark window is merely ugly, while a dark
# palette on a light window is unreadable.
THEME = THEMES["light"]
THEME_NAME = "light"


def init_theme(widget, prefer=None):
    """Pick the palette that matches what Tk is actually going to paint around us.

    Three sources, in order.  OPENM74_THEME wins because it is a debugging override and has
    to work regardless of what is stored; then the user's own choice, because someone who
    picked has said something more specific than their desktop did; then detection.

    The override exists at all because the alternative way to see the other palette is to
    change the whole machine's appearance and restart, which is slow enough that in practice
    nobody checks the theme they are not sitting in -- and a palette nobody looks at is how a
    window full of invisible text ships."""
    global THEME, THEME_NAME
    # Remember the platform's own background FIRST, unconditionally.  Doing it lazily inside
    # dark_theme() is not enough: an explicit preference short-circuits detection, so the
    # very first thing that ever read it could be the revert path -- by which time the
    # window is already painted dark and "restore what the platform had" restores our own
    # colour.  Measured on Linux: starting in Dark and switching to Light left the frame
    # dark around a light window.
    native_bg(widget)
    want = (os.environ.get("OPENM74_THEME") or prefer or "auto").strip().lower()
    THEME_NAME = want if want in THEMES else ("dark" if dark_theme(widget) else "light")
    THEME = THEMES[THEME_NAME]
    style_chrome(widget)
    return THEME_NAME


CHROME_THEMED = False       # did style_chrome actually repaint the chrome this time?
_NATIVE_TTK = None          # the ttk theme the platform started with


def style_chrome(widget):
    """Keep controls consistent with the workspace in either appearance.

    Native title bars and menus stay with the platform. The built-in clam renderer
    lets form controls follow the selected palette, including light content on a dark
    macOS desktop; native controls otherwise leave dark rectangles on the light panel.
    """
    global CHROME_THEMED, _NATIVE_TTK
    CHROME_THEMED = False
    T = THEME
    try:
        st = ttk.Style(widget)
        if _NATIVE_TTK is None:
            _NATIVE_TTK = st.theme_use()        # remembered before we ever change it
        # The dropdown of a combobox is a plain Tk listbox behind the ttk widget, reachable
        # only through the option database -- and the option database is not undone by
        # changing the ttk theme, so it is set for BOTH palettes rather than only for dark.
        for opt, key in (("*TCombobox*Listbox.background", "surface"),
                         ("*TCombobox*Listbox.foreground", "ink"),
                         ("*TCombobox*Listbox.selectBackground", "sig"),
                         ("*TCombobox*Listbox.selectForeground", "on_chip")):
            widget.option_add(opt, T[key])
        if "clam" not in st.theme_names():
            st.theme_use(_NATIVE_TTK)
            if native_bg(widget):
                widget.winfo_toplevel().configure(background=native_bg(widget))
            return
        st.theme_use("clam")
        # '.' is the root style every other one inherits from, so the bulk of the window is
        # covered by this alone; the rest are the widgets whose parts are named separately.
        st.configure(".", background=T["surface_alt"], foreground=T["ink"],
                     fieldbackground=T["surface"], troughcolor=T["surface_head"],
                     bordercolor=T["edge"], lightcolor=T["surface_head"],
                     darkcolor=T["surface_head"], focuscolor=T["sig"],
                     selectbackground=T["sig"], selectforeground=T["on_chip"],
                     insertcolor=T["ink"])
        st.configure("TButton", background=T["surface"], padding=(12, 8))
        st.configure("Workspace.Primary.TButton", background=T["sig"],
                     foreground=T["on_chip"], bordercolor=T["sig"], padding=(14, 10))
        st.map("Workspace.Primary.TButton",
               background=[("disabled", T["surface_alt"]), ("active", T["sig"])],
               foreground=[("disabled", T["ink_faint"]), ("active", T["on_chip"])])
        st.configure("Workspace.Toolbutton", background=T["surface"],
                     foreground=T["ink"], padding=(14, 10))
        st.map("Workspace.Toolbutton",
               background=[("selected", T["sig"]), ("active", T["surface_head"])],
               foreground=[("disabled", T["ink_faint"]), ("selected", T["on_chip"])])
        st.map("TButton",
               background=[("pressed", T["edge"]), ("active", T["rule"]),
                           ("disabled", T["surface_alt"])],
               foreground=[("disabled", T["ink_faint"])])
        st.configure("TNotebook.Tab", background=T["surface_alt"], padding=(10, 4))
        st.map("TNotebook.Tab", background=[("selected", T["surface"])],
               foreground=[("selected", T["ink"])])
        # A read-only combobox draws its text through the LIST colours, not the field ones,
        # so leaving these alone gives dark text on a dark field -- invisible, and invisible
        # in the one control that says which adapter is about to be talked to.
        st.map("TCombobox", fieldbackground=[("readonly", T["surface"])],
               foreground=[("readonly", T["ink"])],
               selectbackground=[("readonly", T["surface"])],
               selectforeground=[("readonly", T["ink"])])
        # Radio and check indicators.  clam fills them from -indicatorbackground, whose
        # default is a pale grey it keeps in both states, so an UNSELECTED control reads as
        # a filled light disc and a selected one as a ring -- backwards, on the control that
        # picks between a verified write and a quick one.  Its own try: these option names
        # belong to clam's element definitions, and a Tk that spells them differently must
        # cost the indicators, not everything configured above them.
        try:
            for w in ("TCheckbutton", "TRadiobutton"):
                st.configure(w, indicatorbackground=T["surface"],
                             indicatorforeground=T["on_chip"])
                st.map(w, indicatorbackground=[("selected", T["sig"]),
                                               ("disabled", T["surface_alt"])])
        except tk.TclError:
            pass
        widget.winfo_toplevel().configure(background=T["surface_alt"])
        CHROME_THEMED = True
    except tk.TclError:
        pass                            # a themed window is not worth failing to open over


def menu_colors():
    """Colours for tk.Menu, which is not a ttk widget and so misses style_chrome entirely.

    Empty on the platforms that paint their own menus -- and that is not only a matter of
    taste on macOS: the menu bar there belongs to the system, and colouring it would make
    this one application's menus disagree with every other application's."""
    if sys.platform in ("win32", "darwin") or THEME_NAME != "dark":
        return {}
    T = THEME
    return dict(background=T["surface_alt"], foreground=T["ink"],
                activebackground=T["sig"], activeforeground=T["on_chip"],
                selectcolor=T["ink"], borderwidth=1)

# Window width, and the column boundaries of the pin table -- module level so that
# tools/check_gui_platform.py measures the geometry the drawing actually uses instead of
# keeping its own copy of these numbers and going stale the first time one of them moves.
#
# The pin column is the one under pressure: "X2 : F2   и   X1 : J1" measures 189 px in
# macOS's UI face, against the 190 px the boundary at 500 used to leave it.  One pixel of
# margin is not a layout, it is a coincidence, and it was found by measuring rather than by
# looking.  The note column has slack to spare (173 px used of 320), so the boundary moves
# instead of the text -- and Windows, where these strings are narrower, only gains room.
# Minimums, not the layout.  The layout is MEASURED -- see layout() below.
#
# These were fixed numbers, tuned by hand against macOS's UI face, and a run in a Linux
# container found what that is worth: the same drawing overflowed every column and every help
# tab, because the default font there is wider.  Hand-tuning against one machine's fonts
# produces a layout that is correct on one machine's fonts.  Two languages made it worse
# again -- "Разрешение программирования" and "Programming enable" are not the same width.
#
# So the boundaries now come from measuring the strings that have to fit inside them, in the
# language actually selected, with the font this platform actually resolved.  The checks then
# verify the RESULT is sane rather than that a constant happened to be big enough.
WIN_W_MIN = 880
LEGEND_LABEL_DX = 26
# Semantic NAMES, not colour values: these tables are built at import time, long before a
# Tk root exists to ask which appearance we are in, so baking values in here is what forced
# a single fixed palette in the first place.  The drawing resolves them through THEME.
PINOUT = (
    # (colour token, circuit key, pin coordinates, note key).  The coordinates are the one
    # column that stays literal: they are identifiers, not prose, and "X2 : H1, H2" reads the
    # same in every language.  Translating them would only introduce a way to get them wrong.
    ("pwr", "pin.pwr_k30", u"X2 : H1, H2", "note.main_power"),
    # J1 removed on purpose, and the note says so.  Written sources list ignition as
    # "F2 AND J1, both", the connector drawing below has always omitted J1 because the bench
    # this was proven on has it unconnected -- and this row went on demanding it anyway, in
    # the same file.  A table that sends someone hunting a pin the diagram does not show, for
    # a wire the documentation says is unnecessary, is worse than no table.
    ("pwr", "pin.pwr_k15", u"X2 : F2", "note.j1"),
    ("gnd", "pin.gnd", u"X2 : G2, G3, G4", "note.not_g1"),
    ("ena", "pin.ena", u"X1 : A4   и   X1 : B2", "note.before_power"),
    ("sig", "pin.sig", u"X1 : G3", "note.obd7"),
    ("mut", "pin.can", u"X1 : E3 / E2", "note.can_unused"),
)


# Connector geometry, taken from the factory pinout drawing rather than guessed: the two
# housings are mirror images of each other, which is exactly the trap this diagram exists
# to prevent -- the same coordinate means a different hole depending on the connector.
# X1: 12 columns lettered M..A left to right (no I), rows 4..1 top to bottom.
# X2:  8 columns lettered A..H left to right,        rows 1..4 top to bottom.
X1_COLS = ("M", "L", "K", "J", "H", "G", "F", "E", "D", "C", "B", "A")
X1_ROWS = (4, 3, 2, 1)
X2_COLS = ("A", "B", "C", "D", "E", "F", "G", "H")
X2_ROWS = (1, 2, 3, 4)

# X1:J1 is deliberately absent.  Written sources list ignition as "F2 AND J1, both",
# but the bench this tool was built and proven on has J1 unconnected and works -- so the
# extra wire is not needed and showing it would send people chasing a pin for nothing.
HIGHLIGHT = {
    ("X2", "H", 1): "pwr", ("X2", "H", 2): "pwr",      # +12 K30
    ("X2", "F", 2): "pwr",                             # +12 K15
    ("X2", "G", 2): "gnd", ("X2", "G", 3): "gnd", ("X2", "G", 4): "gnd",
    ("X1", "A", 4): "ena", ("X1", "B", 2): "ena",      # program enable, BEFORE power
    ("X1", "G", 3): "sig",                             # K-line
}
# CAN is deliberately absent: this program never speaks CAN, so showing those pins would
# only invite people to wire something that plays no part in flashing.
LEGEND = (
    ("pwr", "pin.pwr_k30", "lg.pwr_k30"),
    ("pwr", "pin.pwr_k15", "lg.pwr_k15"),
    ("gnd", "pin.gnd_short", "lg.not_g1"),
    ("ena", "pin.ena", "lg.ena"),
    ("sig", "pin.sig_long", "lg.sig"),
)


_FONTS = {}


def font(family, size, weight="normal"):
    """A cached measuring font.  Tk named fonts are never freed, and layout() runs on every
    drawing, every help tab and every rebuild -- minting fresh ones each time is a slow leak
    for no benefit, since the metrics cannot change without a restart."""
    key = (family, size, weight)
    if key not in _FONTS:
        _FONTS[key] = tkfont.Font(family=family, size=size, weight=weight)
    return _FONTS[key]


def layout():
    """Column boundaries and widths, measured from the text that must fit in them.

    Returns a dict so the two drawings and the window sizing all read the same numbers, in
    the current language, with the fonts this platform actually resolved."""
    ui10 = font(UI_FAMILY, 10)
    ui9 = font(UI_FAMILY, 9)
    mono10 = font(MONO_FAMILY, 10)
    mono11b = font(MONO_FAMILY, 11, "bold")
    mono9b = font(MONO_FAMILY, 9, "bold")

    GAP = 24                                   # breathing room between columns
    x0 = 14
    x1 = x0 + 16 + max(ui10.measure(t(k)) for _, k, _, _ in PINOUT) + GAP
    x2 = x1 + 10 + max(mono11b.measure(p) for _, _, p, _ in PINOUT) + GAP
    x3 = x2 + 10 + max(ui9.measure(t(k)) for _, _, _, k in PINOUT) + 14

    legend_pins_dx = LEGEND_LABEL_DX + max(ui9.measure(t(k)) for _, k, _ in LEGEND) + GAP
    legend_w = legend_pins_dx + max(mono9b.measure(t(k)) for _, _, k in LEGEND) + 24

    # The window has to hold the widest of: the pin table, the connector legend, the warning
    # lines, and the help text -- which is monospace and sized in characters.
    widest_help = 0
    for _title, body in i18n.help_tabs(t("app.device")):
        for line in body.strip("\n").splitlines():
            widest_help = max(widest_help, mono10.measure(line))
    warn = max(ui9.measure(t("dg.connectors_warn")), ui9.measure(t("dg.pinout_warn")))
    need = max(x3, legend_w, 14 + warn, widest_help + 28) + 40      # +40 for the scrollbar
    return {"cols": (x0, x1, x2, x3), "legend_pins_dx": legend_pins_dx,
            "width": max(WIN_W_MIN, need)}


def draw_connectors(parent):
    """Front view of both connectors, as you see them on the ECU.

    Drawn from the coordinates in the factory diagram.  Worth the effort over a plain
    table because the two housings mirror each other: 'G3' is a different hole on X1 than
    on X2, and someone counting holes by eye on the wrong one puts +12 into a signal pin.
    """
    pw, ph, gap = 22, 13, 4                    # pin body and spacing
    # `top` is where the pin grid starts; the block name sits 30 above it and its subtitle
    # 14 above.  At 78 the name landed 10px under the mirrored-connectors warning, so the
    # heading read as part of the warning instead of as a label for the drawing.  There is
    # plenty of room here -- everything below shifts with it, since the legend and the canvas
    # height are both derived from this one number.
    top, x1x, x2x = 102, 24, 470
    rowsh = len(X1_ROWS) * (ph + gap)
    legend_top = top + rowsh + 52
    h = legend_top + len(LEGEND) * 22 + 14
    T, L = THEME, layout()
    c = tk.Canvas(parent, height=h, highlightthickness=0, bg=T["surface"])

    c.create_text(14, 16, anchor="w", fill=T["ink"], font=(UI_FAMILY, 11, "bold"),
                  text=t("dg.connectors_title"))
    c.create_text(14, 38, anchor="w", fill=T["warn"], font=(UI_FAMILY, 9),
                  text=t("dg.connectors_warn"))

    def block(ox, name, cols, rows, subtitle):
        w = len(cols) * (pw + gap) + gap
        hh = rowsh + gap
        c.create_text(ox + w / 2, top - 30, text=name, fill=T["ink"],
                      font=(UI_FAMILY, 10, "bold"))
        c.create_text(ox + w / 2, top - 14, text=subtitle, fill=T["ink_faint"],
                      font=(UI_FAMILY, 8))
        c.create_rectangle(ox - 6, top - 6, ox + w + 6, top + hh + 6,
                           outline=T["edge"], width=2)
        for ci, col in enumerate(cols):
            cx = ox + gap + ci * (pw + gap) + pw / 2
            for ri, row in enumerate(rows):
                y = top + gap + ri * (ph + gap)
                colour = T.get(HIGHLIGHT.get((name, col, row)) or "", None)
                c.create_rectangle(cx - pw / 2, y, cx + pw / 2, y + ph,
                                   fill=colour or T["pin_off"],
                                   outline=colour or T["pin_off"])
                if colour:                      # name the pins that matter
                    c.create_text(cx, y + ph / 2, text="%s%d" % (col, row),
                                  fill=T["on_chip"], font=(UI_FAMILY, 7, "bold"))
                if ci == 0:                     # row numbers down the left
                    c.create_text(ox - 16, y + ph / 2, text=str(row),
                                  fill=T["ink_soft"], font=(UI_FAMILY, 8))
            c.create_text(cx, top - 2, text=col, fill=T["ink_soft"], font=(UI_FAMILY, 8))
            c.create_text(cx, top + hh + 2, text=col, fill=T["ink_soft"],
                          font=(UI_FAMILY, 8))
        return w

    block(x1x, "X1", X1_COLS, X1_ROWS, t("dg.x1_sub"))
    block(x2x, "X2", X2_COLS, X2_ROWS, t("dg.x2_sub"))
    # Inside a scrolling container nothing stretches this for us, and a canvas defaults
    # to a width far narrower than the drawing -- which silently cut the right-hand
    # connector off.  Size it to what was actually drawn.
    c.update_idletasks()
    c.configure(width=max(x[2] for x in (c.bbox(i) for i in c.find_all())) + 16)

    for i, (name, what, pins) in enumerate(LEGEND):
        colour = T[name]
        y = legend_top + i * 22
        c.create_rectangle(x1x, y + 4, x1x + 16, y + 15, fill=colour, outline=colour)
        c.create_text(x1x + LEGEND_LABEL_DX, y + 10, anchor="w", text=t(what),
                      fill=T["ink"], font=(UI_FAMILY, 9))
        c.create_text(x1x + L["legend_pins_dx"], y + 10, anchor="w", text=t(pins),
                      fill=colour,
                      font=(MONO_FAMILY, 9, "bold"))
    return c


def draw_pinout(parent):
    """Draw the pin table.  Returns the canvas so the caller can pack it."""
    rows, rh, top = len(PINOUT), 34, 78        # same breathing room under the warning line
    # +1 for the header row: leaving it out clipped the table and the text below it
    # rode up over the last lines
    h = top + (rows + 1) * rh + 14
    T, L = THEME, layout()
    c = tk.Canvas(parent, height=h, highlightthickness=0, bg=T["surface"])

    c.create_text(14, 16, anchor="w", text=t("dg.pinout_title"), fill=T["ink"],
                  font=(UI_FAMILY, 11, "bold"))
    c.create_text(14, 38, anchor="w", fill=T["warn"], font=(UI_FAMILY, 9),
                  text=t("dg.pinout_warn"))

    x0, x1, x2, x3 = L["cols"]
    c.create_rectangle(x0, top, x3, top + rh, fill=T["surface_head"], outline=T["edge"])
    for x, key in ((x0 + 10, "dg.col_circuit"), (x1 + 10, "dg.col_pins"),
                   (x2 + 10, "dg.col_note")):
        c.create_text(x, top + rh / 2, anchor="w", text=t(key), fill=T["ink"],
                      font=(UI_FAMILY, 9, "bold"))

    for i, (name, what, pins, note) in enumerate(PINOUT):
        colour = T[name]
        y = top + (i + 1) * rh
        if i % 2:
            c.create_rectangle(x0, y, x3, y + rh, fill=T["surface_alt"], outline="")
        c.create_rectangle(x0, y + 6, x0 + 5, y + rh - 6, fill=colour, outline="")
        c.create_text(x0 + 16, y + rh / 2, anchor="w", text=t(what), fill=T["ink"],
                      font=(UI_FAMILY, 10))
        c.create_text(x1 + 10, y + rh / 2, anchor="w", text=pins, fill=colour,
                      font=(MONO_FAMILY, 11, "bold"))
        c.create_text(x2 + 10, y + rh / 2, anchor="w", text=t(note), fill=T["ink_soft"],
                      font=(UI_FAMILY, 9))
        c.create_line(x0, y + rh, x3, y + rh, fill=T["rule"])
    c.create_rectangle(x0, top, x3, top + (rows + 1) * rh, outline=T["edge"])
    c.configure(width=x3 + 14)
    return c


# Raw exception text is useless to the person holding the cable.  Every failure we have
# actually hit on the bench is translated into the action that fixes it.
# Raw failure text from the engine -> the action that fixes it.  The needle stays English
# because it matches the engine's own log, which is English by design; only the advice is
# translated, because the advice is the part a person acts on.
WHY = (
    (u"Write timeout", "why.write_timeout"),
    # Ahead of the generic "could not open port", which pyserial also puts in this message:
    # first match wins, and on Linux a refused open is almost never a port held by another
    # program.  It is group membership, and "close the other program" sends someone hunting
    # for a program that does not exist.
    # Ahead of the permission and busy needles: a wedged adapter opens fine and then
    # refuses every setting, so the message mentions neither permission nor a busy port.
    (u"refuses every setting", "why.adapter_wedged"),
    (u"Permission denied", "why.no_permission"),
    (u"could not open port", "why.port_busy"),
    (u"Access is denied", "why.access_denied"),
    (u"no 0xD5", "why.no_ack"),
    (u"pre-flight backup FAILED", "why.backup_failed"),
    (u"VERIFY FAILED", "why.verify_failed"),
    (u"LINK LOST", "why.link_lost"),
)


def inspect_image_path(path):
    if not path:
        return None, "ui.no_image"
    try:
        info = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None, "ui.image_not_found"
    except PermissionError:
        return None, "ui.image_no_access"
    except (OSError, ValueError):
        return None, "ui.image_path_error"
    if stat.S_ISDIR(info.st_mode):
        return None, "ui.image_is_folder"
    if not stat.S_ISREG(info.st_mode):
        return None, "ui.image_not_regular"
    return (path, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns), None


def image_signature(path):
    return inspect_image_path(path)[0]


def read_write_image(path):
    """Read only one regular full image; a special file must never stall the preflight."""
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size != K.FLASH_SIZE:
            raise ValueError("size")
        data = stream.read(K.FLASH_SIZE + 1)
    if len(data) != K.FLASH_SIZE:
        raise ValueError("size")
    return data


def inspect_write_image(path):
    try:
        data = read_write_image(path)
    except PermissionError:
        return "ui.image_no_access", None
    except (OSError, ValueError):
        return "ui.file_checksum_read_error", None
    if job_record.is_trial_image(data):
        return "record.trial_only", None
    try:
        verdict = image_checksum_verdict(data)
    except Exception:
        verdict = "ui.file_checksum_failed"
    return verdict, data


def file_checksum_preview(path):
    return inspect_write_image(path)[0]


def storage_preflight(directory):
    try:
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".openm74-probe-") as probe:
            probe.write(b"1")
            probe.flush()
        free = shutil.disk_usage(directory).free
    except (OSError, ValueError) as exc:
        return None, t("ui.storage_denied", directory, str(exc))
    if free < K.FLASH_SIZE:
        return free, t("ui.storage_low", directory, free, K.FLASH_SIZE)
    return free, None


@dataclass(frozen=True)
class WriteReview:
    signature: tuple
    image: bytes
    settings: tuple


def image_checksum_verdict(data):
    if (words := checksum.preproduction_stock_sum(data)) is not None:
        return ("ui.preproduction_sum", *words)
    ok, _, _, _ = checksum.status(data)
    return {True: "ui.file_checksum_match", False: "ui.file_checksum_mismatch",
            None: "ui.file_checksum_unknown"}[ok]


def checksum_preview_text(result):
    return t(*result) if isinstance(result, tuple) else t(result)


def compare_local_files(paths, cancelled, signatures=None):
    inspection = inspect_local_files(paths, cancelled, signatures)
    return inspection[:2] if inspection is not None else None


def hex_excerpt(offset, samples):
    start = max(0, offset - 4)
    width = max(map(len, samples))
    lines = [t("ui.hash_hex", offset)]
    for i, sample in enumerate(samples):
        cells = []
        for col in range(width):
            byte = f"{sample[col]:02X}" if col < len(sample) else "--"
            cells.append(f"[{byte}]" if start + col == offset else f" {byte} ")
        lines.append(f"{t('ui.hash_file', i + 1)}  0x{start:08X}  " + "".join(cells).rstrip())
    return "\n".join(lines)


class DifferenceIndex:
    """Fixed-width records; spill large indexes to an anonymous temporary file."""
    record = struct.Struct("<QQ")

    def __init__(self):
        self.stream = tempfile.SpooledTemporaryFile(max_size=64*1024, mode="w+b")
        self.lock = threading.Lock()
        self.count = 0
        self.error = None

    def append(self, start, end):
        # Closing a comparison can race its worker. Only one short write holds the lock.
        with self.lock:
            if self.stream.closed or self.error:
                return
            try:
                self.stream.write(self.record.pack(start, end))
            except OSError as exc:
                self.error = str(exc)
            else:
                self.count += 1

    def get(self, index):
        self.stream.seek(self.record.size * index)
        data = self.stream.read(self.record.size)
        if len(data) != self.record.size:
            raise OSError(t("ui.range_index_error"))
        return self.record.unpack(data)

    def containing(self, offset):
        lo, hi = 0, self.count
        while lo < hi:
            mid = (lo + hi) // 2
            start, end = self.get(mid)
            if offset < start:
                hi = mid
            elif offset >= end:
                lo = mid + 1
            else:
                return mid
        return None

    def close(self):
        with self.lock:
            try:
                self.stream.close()
            except OSError as exc:
                self.error = str(exc)


def range_samples(signatures, offset):
    """Read at most nine bytes per reviewed file. Check both the handle and its path."""
    samples = []
    start = max(0, offset - 4)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    for signature in signatures:
        path = signature[0]
        with os.fdopen(os.open(path, flags), "rb", buffering=0) as stream:
            info = os.fstat(stream.fileno())
            # Windows can report different timestamps via stat and fstat. Check
            # identity across APIs, then compare timestamps within each API.
            if (not stat.S_ISREG(info.st_mode)
                    or (info.st_dev, info.st_ino, info.st_size) != signature[1:4]
                    or image_signature(path) != signature):
                raise ValueError(t("ui.hash_stale"))
            size = max(0, min(signature[3], offset+5) - start)
            stream.seek(start)
            data = stream.read(size)
            after = os.fstat(stream.fileno())
            if (len(data) != size or after.st_size != info.st_size
                    or after.st_mtime_ns != info.st_mtime_ns
                    or after.st_ctime_ns != info.st_ctime_ns):
                raise ValueError(t("ui.hash_stale"))
            samples.append(data)
    if any(image_signature(sig[0]) != sig for sig in signatures):
        raise ValueError(t("ui.hash_stale"))
    return samples


def format_ranges(first_ranges, count):
    lines = [t("ui.hash_ranges", len(first_ranges), count)]
    lines.extend(t("ui.hash_range", start, end - 1, end - start) for start, end in first_ranges)
    return "\n".join(lines)


def inspect_local_files(paths, cancelled, signatures=None, *, include_excerpt=False, on_range=None):
    """Hash, compare and inspect ROM checksums using one read of each selected file."""
    if signatures is None:
        signatures = [image_signature(path) if path else None for path in paths]
    digests = [hashlib.sha256(), hashlib.sha256()]
    errors = ["", ""]
    sizes = [signature[3] if signature else None for signature in signatures]
    images = [bytearray() if size in (0xC0000, K.FLASH_SIZE) else None for size in sizes]
    # st_dev and st_ino also identify hard links and resolved symlinks.
    same_file = all(signatures) and signatures[0][1:3] == signatures[1][1:3]
    compare = all(signatures) and not same_file
    read_bytes = [0, 0]
    differences, first = 0, None
    open_start = None
    range_count = 0
    first_ranges = []

    def close_range(end):
        nonlocal open_start, range_count
        range_count += 1
        if on_range is not None:
            on_range(open_start, end)
        if len(first_ranges) < 3:
            first_ranges.append((open_start, end))
        open_start = None

    anchor = None
    samples = [bytearray(), bytearray()]
    previous = [b"", b""]
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with ExitStack() as opened:
        streams = [None, None]
        for i, path in enumerate(paths):
            if not path:
                continue
            try:
                if not signatures[i]:
                    raise OSError(t("ui.hash_unreadable"))
                stream = opened.enter_context(os.fdopen(os.open(path, flags), "rb"))
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode)
                        or (info.st_dev, info.st_ino) != signatures[i][1:3]):
                    raise OSError(t("ui.hash_changed"))
                streams[i] = stream
            except (OSError, ValueError) as exc:
                errors[i] = getattr(exc, "strerror", None) or str(exc)

        while any(streams):
            if cancelled.is_set():
                return None
            chunks = [b"", b""]
            for i, stream in enumerate(streams):
                if stream is None:
                    continue
                try:
                    chunks[i] = stream.read(256 * 1024)
                    digests[i].update(chunks[i])
                    if images[i] is not None:
                        if len(images[i]) + len(chunks[i]) <= sizes[i]:
                            images[i].extend(chunks[i])
                        else:
                            images[i] = None  # a growing file must not defeat the size limit
                except OSError as exc:
                    errors[i] = exc.strerror or str(exc)
                if not chunks[i]:
                    streams[i] = None
            left, right = chunks
            overlap = min(len(left), len(right))
            if compare and overlap and left[:overlap] != right[:overlap]:
                for index, (a, b) in enumerate(zip(left, right)):
                    if a != b:
                        differences += 1
                        if first is None:
                            first = read_bytes[0] + index
                        if (include_excerpt or on_range is not None) and open_start is None:
                            open_start = read_bytes[0] + index
                    elif open_start is not None:
                        close_range(read_bytes[0] + index)
            elif overlap and open_start is not None:
                close_range(read_bytes[0])
            if include_excerpt and compare:
                if anchor is None:
                    anchor = first
                    if anchor is None and len(left) != len(right):
                        anchor = min(sizes)
                    if anchor is None:
                        previous = [chunk[-4:] for chunk in chunks]
                    else:
                        for i, prev in enumerate(previous):
                            needed = max(0, read_bytes[i] - max(0, anchor - 4))
                            if needed:
                                samples[i].extend(prev[-needed:])
                if anchor is not None:
                    for i, chunk in enumerate(chunks):
                        start = max(0, anchor - 4 - read_bytes[i])
                        stop = anchor + 5 - read_bytes[i]
                        if stop > start:
                            samples[i].extend(chunk[start:stop])
            read_bytes[0] += len(left)
            read_bytes[1] += len(right)

    for i, signature in enumerate(signatures):
        if signature and not errors[i] and (read_bytes[i] != sizes[i]
                                            or image_signature(paths[i]) != signature):
            errors[i] = t("ui.hash_changed")
        elif not errors[i] and sizes[i] == 0:
            errors[i] = t("ui.hash_empty")
    hashes = [digest.hexdigest().upper() if path and not error else ""
              for path, error, digest in zip(paths, errors, digests)]
    message = "\n".join(f"{t('ui.hash_file', i + 1)}: {error}"
                        for i, error in enumerate(errors) if error)
    if not message and all(hashes):
        if same_file:
            message = t("ui.hash_same_file")
        elif sizes[0] != sizes[1]:
            common = min(sizes)
            longer = 1 if sizes[0] > sizes[1] else 2
            prefix = (t("ui.hash_overlap_differ", differences, first) if differences
                      else t("ui.hash_overlap_match", common))
            tail = t("ui.hash_extra_bytes", longer, common, max(sizes) - common)
            message = "\n".join((t("ui.hash_sizes", *sizes), prefix, tail))
        elif differences:
            message = t("ui.hash_differ", differences, first)
        else:
            message = t("ui.hash_match")
    checksums = []
    for digest, image in zip(hashes, images):
        if not digest:
            checksums.append(None)
        elif image is None:
            checksums.append("ui.hash_rom_size")
        else:
            try:
                verdict = image_checksum_verdict(bytes(image))
            except Exception:
                verdict = "ui.file_checksum_failed"
            if verdict == "ui.file_checksum_mismatch":
                verdict = "ui.hash_rom_mismatch"
            checksums.append(verdict)
    if (include_excerpt or on_range is not None) and compare and all(hashes):
        if sizes[0] != sizes[1] and open_start is None:
            open_start = min(sizes)
        if open_start is not None:
            close_range(max(sizes))
    if include_excerpt:
        excerpt = ""
        if anchor is not None and all(hashes):
            excerpt = hex_excerpt(anchor, samples) + "\n" + format_ranges(first_ranges, range_count)
        return hashes, message, checksums, excerpt, anchor if excerpt else None
    return hashes, message, checksums


def export_ranges_csv(destination, signatures, hashes, cancelled):
    """Publish a complete report only after reproducing the two reviewed file digests."""
    paths = [sig[0] for sig in signatures]
    if not destination.lower().endswith(".csv"):
        raise ValueError(t("ui.csv_suffix"))

    def output_state():
        try:
            entry = os.lstat(destination)
        except FileNotFoundError:
            return None
        if (not stat.S_ISREG(entry.st_mode)
                or any((entry.st_dev, entry.st_ino) == sig[1:3] for sig in signatures)):
            raise ValueError(t("ui.csv_unsafe"))
        return entry.st_dev, entry.st_ino, entry.st_size, entry.st_mtime_ns, entry.st_ctime_ns

    original = output_state()
    if [image_signature(path) for path in paths] != signatures:
        raise ValueError(t("ui.hash_stale"))
    temporary = tempfile.NamedTemporaryFile(mode="w", encoding="ascii", newline="",
                                            dir=os.path.dirname(os.path.abspath(destination)),
                                            prefix=".openm74-", suffix=".tmp", delete=False)
    staged = temporary.name
    try:
        with temporary as report:
            report.write("start_hex,end_hex_inclusive,length_bytes\r\n")

            def write_range(start, end):
                report.write(f"0x{start:08X},0x{end-1:08X},{end-start}\r\n")

            result = inspect_local_files(paths, cancelled, signatures, on_range=write_range)
            if cancelled.is_set():
                return
            if not all(result[0]):
                raise ValueError(result[1])
            if result[0] != hashes:
                raise ValueError(t("ui.hash_stale"))
        if original != output_state():
            raise ValueError(t("ui.csv_target_changed"))
        if [image_signature(path) for path in paths] != signatures:
            raise ValueError(t("ui.hash_stale"))
        if not cancelled.is_set():
            os.replace(staged, destination)
            staged = None
    finally:
        if staged is not None:
            os.unlink(staged)


class FileComparison(tk.Toplevel):
    def __init__(self, parent, first="", second=""):
        super().__init__(parent)
        self.title(t("ui.hash_compare"))
        self.transient(parent)
        self.columnconfigure(1, weight=1)
        self.workspace_source = first
        self.paths = [tk.StringVar(self, first), tk.StringVar(self, second)]
        self.hashes = [tk.StringVar(self), tk.StringVar(self)]
        self.checksums = [tk.StringVar(self), tk.StringVar(self)]
        self.path_entries = []
        self.status = tk.StringVar(self)
        self.results = queue.Queue()
        self.cancelled = threading.Event()
        self.buttons = []
        self.pending = None
        self.watch_id = None
        self.reviewed = None
        self.failed_paths = []
        self.range_index = None
        self.export_pending = None
        self.export_results = queue.Queue()
        for i in range(2):
            row = i * 3
            ttk.Label(self, text=t("ui.hash_file", i + 1)).grid(row=row, column=0, padx=8, pady=6)
            entry = ttk.Entry(self, textvariable=self.paths[i], state="readonly")
            entry.grid(row=row, column=1, sticky="ew")
            self.path_entries.append(entry)
            choose = ttk.Button(self, text=t("ui.choose"), command=lambda n=i: self.pick(n))
            choose.grid(row=row, column=2, padx=8)
            self.buttons.append(choose)
            ttk.Label(self, text="SHA-256").grid(row=row+1, column=0, padx=8)
            ttk.Entry(self, textvariable=self.hashes[i], width=65, font=(MONO_FAMILY, 10),
                      state="readonly").grid(row=row+1, column=1, sticky="ew")
            copy = ttk.Button(self, text=t("ui.copy"), command=lambda n=i: self.copy_hash(n))
            copy.grid(row=row+1, column=2, padx=8)
            copy.state(["disabled"])
            self.buttons.append(copy)
            ttk.Label(self, text=t("ui.hash_rom_label")).grid(row=row+2, column=0, padx=8)
            ttk.Label(self, textvariable=self.checksums[i], wraplength=520, justify="left").grid(
                row=row+2, column=1, columnspan=2, sticky="w", padx=(0, 8))
        ttk.Label(self, textvariable=self.status, wraplength=520, justify="left").grid(
            row=6, column=0, columnspan=3, padx=8, pady=8)
        self.excerpt = ttk.Label(self, font=(MONO_FAMILY, 10), justify="left")
        self.excerpt.grid(row=7, column=0, columnspan=3, sticky="w", padx=8, pady=(0, 8))
        self.excerpt.grid_remove()
        ttk.Label(self, text=t("ui.hash_scope"), wraplength=520).grid(
            row=8, column=0, columnspan=3, padx=8, pady=(0, 8))
        actions = ttk.Frame(self)
        actions.grid(row=9, column=0, columnspan=3, pady=(0, 8))
        self.recheck = ttk.Button(actions, text=t("ui.hash_recheck"), command=self.refresh)
        self.recheck.grid(row=0, column=0, padx=4)
        self.range_position = 0
        self.selected_end = None
        self.selected_offset = None
        self.navigation = ttk.Frame(self)
        self.navigation.grid(row=10, column=0, columnspan=3, pady=(0, 8))
        self.previous_btn = ttk.Button(self.navigation, text=t("ui.range_previous"),
                                       command=lambda: self.select_range(self.range_position - 1))
        self.previous_btn.grid(row=0, column=0)
        self.range_label = ttk.Label(self.navigation)
        self.range_label.grid(row=0, column=1, padx=8)
        self.next_btn = ttk.Button(self.navigation, text=t("ui.range_next"),
                                   command=lambda: self.select_range(self.range_position + 1))
        self.next_btn.grid(row=0, column=2)
        jump = ttk.Frame(self.navigation)
        jump.grid(row=1, column=0, columnspan=3, pady=(4, 0))
        ttk.Label(jump, text=t("ui.range_query")).pack(side="left")
        self.range_query = ttk.Entry(jump, width=14)
        self.range_query.pack(side="left", padx=4)
        self.range_query.bind("<Return>", self.jump_to_range)
        self.range_copy_btn = ttk.Button(jump, text=t("ui.range_copy"), command=self.copy_range)
        self.jump_btn = ttk.Button(jump, text=t("ui.range_go"), command=self.jump_to_range)
        self.jump_btn.pack(side="left")
        self.range_copy_btn.pack(side="left", padx=4)
        self.jump_error = ttk.Label(self.navigation, wraplength=420, justify="left")
        self.jump_error.grid(row=2, column=0, columnspan=3)
        self.jump_error.grid_remove()
        self.navigation.grid_remove()
        self.offset_btn = ttk.Button(actions, command=self.copy_offset)
        self.offset_btn.grid(row=0, column=1, padx=4)
        self.offset_btn.grid_remove()
        self.export_btn = ttk.Button(actions, text=t("ui.csv_export"), command=self.export_csv)
        self.export_btn.grid(row=0, column=2, padx=4)
        self.export_btn.state(["disabled"])
        self.recheck.state(["disabled"])
        self.refresh()

    def pick(self, index):
        path = filedialog.askopenfilename(parent=self, filetypes=[
            (t("ui.image_files"), "*.bin"), (t("ui.all_files"), "*")])
        if path:
            self.paths[index].set(path)
            self.refresh()

    def invalidate_if_changed(self):
        if not self.reviewed:
            return False
        changed = any(signature and image_signature(signature[0]) != signature
                      for signature in self.reviewed)
        if changed:
            self.reviewed = None
            for i, value in enumerate(self.hashes):
                value.set("")
                self.checksums[i].set("")
                self.buttons[i*2+1].state(["disabled"])
            self.clear_difference()
            self.status.set(t("ui.hash_stale"))
        return changed

    def watch_files(self, retry=True):
        self.watch_id = None
        if retry and any(image_signature(path) != sig for path, sig in self.failed_paths):
            self.refresh()
            return
        self.invalidate_if_changed()
        if self.reviewed or self.failed_paths:
            self.watch_id = self.after(1500, self.watch_files)

    def copy_hash(self, index):
        if self.invalidate_if_changed() or not self.hashes[index].get():
            return
        self.clipboard_clear()
        self.clipboard_append(self.hashes[index].get())

    def show_position(self, position, start, end):
        self.jump_error.grid_remove()
        self.selected_end = end - 1
        self.range_copy_btn.configure(text=t("ui.range_copy"))
        self.range_position = position
        self.range_label.configure(text=t("ui.range_position", position+1, self.range_index.count,
                                          start, end-1, end-start))
        self.previous_btn.state(["disabled" if position == 0 else "!disabled"])
        self.next_btn.state(["disabled" if position+1 == self.range_index.count else "!disabled"])
        self.navigation.grid()

    def jump_to_range(self, event=None):
        if self.invalidate_if_changed() or self.range_index is None or not self.reviewed:
            return
        query = self.range_query.get().strip().lower()
        error = None
        position = None
        if query.startswith(("0x", "@0x")):
            parts = query.removeprefix("@").split("-")
            if len(parts) > 2 or any(not p.startswith("0x") or not p[2:]
                                     or any(c not in "0123456789abcdef" for c in p[2:])
                                     for p in parts):
                error = t("ui.range_bad_query")
            elif any(len(p[2:].lstrip("0")) > 16 for p in parts):
                error = t("ui.range_outside_files")
            else:
                start, end = int(parts[0], 16), int(parts[-1], 16)
                if end < start:
                    error = t("ui.range_reversed")
                elif end >= max(sig[3] for sig in self.reviewed):
                    error = t("ui.range_outside_files")
                else:
                    try:
                        position = self.range_index.containing(start)
                        if len(parts) == 2 and (
                                position is None or end >= self.range_index.get(position)[1]):
                            error = t("ui.range_not_inside")
                        elif position is None:
                            error = t("ui.range_equal_at", start)
                    except OSError as exc:
                        error = str(exc)
        elif query.isascii() and query.isdecimal():
            digits = query.lstrip("0")
            count = self.range_index.count
            if not digits or len(digits) > len(str(count)) or int(digits) > count:
                error = t("ui.range_bad_number", count)
            else:
                position = int(digits) - 1
        else:
            error = t("ui.range_bad_query")
        if error:
            if self.invalidate_if_changed():
                return "break"
            self.jump_error.configure(text=error)
            self.jump_error.grid()
        elif position is not None:
            self.select_range(position)
        self.range_query.selection_range(0, "end")
        return "break"

    def select_range(self, position):
        if self.invalidate_if_changed() or self.range_index is None or not self.reviewed:
            return
        if not 0 <= position < self.range_index.count:
            return
        try:
            start, end = self.range_index.get(position)
            samples = range_samples(self.reviewed, start)
            overview = [self.range_index.get(i) for i in range(min(3, self.range_index.count))]
        except (OSError, ValueError) as exc:
            if not self.invalidate_if_changed():
                messagebox.showerror(t("ui.hash_compare"), str(exc), parent=self)
            return
        self.selected_offset = start
        self.offset_btn.configure(text=t("ui.hash_copy_offset", f"@0x{start:X}"))
        self.excerpt.configure(text=hex_excerpt(start, samples) + "\n"
                               + format_ranges(overview, self.range_index.count))
        self.show_position(position, start, end)

    def clear_difference(self):
        if self.range_index is not None:
            self.range_index.close()
            self.range_index = None
        self.navigation.grid_remove()
        self.range_query.delete(0, "end")
        self.jump_error.grid_remove()
        self.selected_end = None
        self.selected_offset = None
        self.offset_btn.grid_remove()
        self.excerpt.configure(text="")
        self.excerpt.grid_remove()
        self.export_btn.state(["disabled"])

    def copy_range(self):
        if self.invalidate_if_changed() or self.selected_end is None:
            return
        query = f"@0x{self.selected_offset:X}-0x{self.selected_end:X}"
        self.clipboard_clear()
        self.clipboard_append(query)
        self.range_copy_btn.configure(text=t("ui.range_copied"))

    def copy_offset(self):
        if self.invalidate_if_changed() or self.selected_offset is None:
            return
        query = f"@0x{self.selected_offset:X}"
        self.clipboard_clear()
        self.clipboard_append(query)
        self.offset_btn.configure(text=t("ui.hash_copied_offset", query))

    def export_csv(self):
        if (self.export_pending is not None or self.invalidate_if_changed()
                or not self.reviewed or len(self.reviewed) != 2 or not self.excerpt.cget("text")):
            return
        signatures = self.reviewed.copy()
        hashes = [value.get() for value in self.hashes]
        destination = filedialog.asksaveasfilename(
            parent=self, title=t("ui.csv_export"), defaultextension=".csv",
            initialfile="differences.csv", filetypes=[("CSV", "*.csv")])
        if (not destination or not self.winfo_exists() or self.invalidate_if_changed()
                or self.reviewed != signatures):
            return
        for button in (self.export_btn, self.recheck, self.buttons[0], self.buttons[2]):
            button.state(["disabled"])
        self.export_btn.configure(text=t("ui.csv_saving"))
        results, cancelled = self.export_results, self.cancelled

        def save():
            try:
                export_ranges_csv(destination, signatures, hashes, cancelled)
            except (OSError, ValueError) as exc:
                results.put((False, str(exc)))
            else:
                results.put((True, destination))

        threading.Thread(target=save).start()
        self.poll_export()

    def poll_export(self):
        try:
            ok, detail = self.export_results.get_nowait()
        except queue.Empty:
            self.export_pending = self.after(60, self.poll_export)
            return
        self.export_pending = None
        self.export_btn.configure(text=t("ui.csv_export"))
        for button in (self.recheck, self.buttons[0], self.buttons[2]):
            button.state(["!disabled"])
        if not self.invalidate_if_changed() and self.reviewed and self.excerpt.cget("text"):
            self.export_btn.state(["!disabled"])
        if ok:
            messagebox.showinfo(t("ui.csv_export"), t("ui.csv_saved", detail), parent=self)
        else:
            messagebox.showerror(t("ui.csv_export"), detail, parent=self)

    def refresh(self):
        paths = [v.get() for v in self.paths]
        if not any(paths) or self.pending is not None:
            return
        if self.watch_id is not None:
            self.after_cancel(self.watch_id)
            self.watch_id = None
        self.reviewed = None
        self.failed_paths = []
        self.recheck.state(["disabled"])
        for button in self.buttons:
            button.state(["disabled"])
        for value in self.hashes + self.checksums:
            value.set("")
        self.clear_difference()
        self.status.set(t("ui.hash_busy"))
        result, cancelled = self.results, self.cancelled
        index = self.range_index = DifferenceIndex()

        def compare():
            signatures = [image_signature(path) if path else None for path in paths]
            comparison = inspect_local_files(paths, cancelled, signatures, include_excerpt=True,
                                             on_range=index.append)
            if comparison is not None:
                result.put((*comparison, signatures))

        threading.Thread(target=compare, daemon=True).start()
        self.poll()

    def poll(self):
        try:
            hashes, message, checksums, excerpt, offset, signatures = self.results.get_nowait()
        except queue.Empty:
            self.pending = self.after(60, self.poll)
            return
        self.pending = None
        for i, digest in enumerate(hashes):
            self.path_entries[i].xview_moveto(1.0)
            self.hashes[i].set(digest)
            self.checksums[i].set(checksum_preview_text(checksums[i]) if checksums[i] else "")
            self.buttons[i*2].state(["!disabled"])
            if digest:
                self.buttons[i*2+1].state(["!disabled"])
        self.failed_paths = [(path.get(), sig) for path, sig, digest
                             in zip(self.paths, signatures, hashes) if path.get() and not digest]
        if self.failed_paths:
            message += "\n" + t("ui.hash_retry_changed")
        self.status.set(message)
        if offset is not None:
            self.selected_offset = offset
            self.offset_btn.configure(text=t("ui.hash_copy_offset", f"@0x{offset:X}"))
            self.offset_btn.grid()
            self.excerpt.configure(text=excerpt)
            self.excerpt.grid()
            self.export_btn.state(["!disabled"])
            if self.range_index.error:
                self.status.set(message + "\n" + t("ui.range_index_error"))
            elif self.range_index.count:
                try:
                    start, end = self.range_index.get(0)
                except OSError:
                    self.status.set(message + "\n" + t("ui.range_index_error"))
                else:
                    self.show_position(0, start, end)
        self.recheck.state(["!disabled"])
        # The signature describing the hash comes from the same worker pass.
        self.reviewed = [sig for sig, digest in zip(signatures, hashes) if digest] or None
        self.watch_files(retry=False)

    def destroy(self):
        self.cancelled.set()
        if self.range_index is not None:
            self.range_index.close()
        if self.export_pending is not None:
            self.after_cancel(self.export_pending)
        if self.watch_id is not None:
            self.after_cancel(self.watch_id)
        if self.pending is not None:
            self.after_cancel(self.pending)
        super().destroy()


def reveal_file(path):
    """Select the file in Finder/Explorer, or open its containing directory on Unix."""
    if sys.platform == "darwin":
        return subprocess.Popen(["open", "-R", path])
    if sys.platform == "win32":
        return subprocess.Popen(["explorer.exe", "/select,", os.path.normpath(path)])
    return subprocess.Popen(["xdg-open", os.path.dirname(path)])


class App:
    offline = False

    def __init__(self, root, *, offline=False, record_dir=None):
        self.offline = offline
        self.record_dir = record_dir
        self.root = root
        self.q = queue.Queue()
        self.busy = False
        self.last_was_write = False
        self.session = None
        self.job = K.JobEvidence("read")
        self._worker = None
        self._closing = False
        self._evbuf = ""
        root.title(t("app.title") + (" · " + t("offline.title") if offline else ""))
        self.set_window_icon(root)
        root.geometry("1080x790")
        root.minsize(1000, 760)

        cfg = load_config()
        prefer = cfg.get("theme")
        init_theme(root, prefer if isinstance(prefer, str) else None)
        self.soft = THEME["ink_soft"]

        self.build_menu(root)
        self.operation = tk.StringVar(value="write" if offline else "read")
        self.port = tk.StringVar()
        self.path = tk.StringVar()
        self.read_output = ""
        self._saved_file = None
        self._preview_key = self._preview_result = self._preview_image = None
        self._preview_busy = False
        self.outdir = data_dir()
        self.mode = tk.StringVar(value="reliable")
        self.resume = tk.BooleanVar(value=False)
        self.record_selection = None
        self.identity = tk.StringVar(value=t("ui.ecu_unchecked"))
        self.file_info = tk.StringVar()
        self.operation_note = tk.StringVar()
        self.status = tk.StringVar(value=t("st.ready"))
        self._input_controls = []

        # Native menus remain on the platform; the workspace and controls share the
        # same palette as the help and log panes.
        T = THEME
        shell = tk.Frame(root, bg=T["surface_alt"], padx=24, pady=18)
        shell.pack(fill="both", expand=True)

        def label(parent, text=None, variable=None, size=10, muted=False, bold=False):
            return tk.Label(parent, text=text, textvariable=variable, bg=parent.cget("bg"),
                            fg=T["ink_soft" if muted else "ink"], anchor="w", justify="left",
                            font=(UI_FAMILY, size, "bold" if bold else "normal"))

        def panel(parent):
            return tk.Frame(parent, bg=T["surface"], padx=20, pady=16,
                            highlightthickness=1, highlightbackground=T["rule"])

        header = tk.Frame(shell, bg=T["surface_alt"])
        header.pack(fill="x", pady=(0, 18))
        label(header, "openm74", size=24, bold=True).pack(side="left")
        subtitle = t("offline.title") if offline else "M74 CAN · K-line BSL"
        label(header, subtitle, muted=True).pack(side="left", padx=20)
        ttk.Button(header, text=t("ui.help_btn"), command=self.help_window).pack(side="right")

        body = tk.Frame(shell, bg=T["surface_alt"])
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)
        sidebar = panel(body)
        sidebar.grid(row=0, column=0, sticky="nsew", padx=(0, 18))
        sidebar.configure(width=254)
        sidebar.grid_propagate(False)
        sidebar.pack_propagate(False)
        label(sidebar, t("ui.connection"), size=15, bold=True).pack(anchor="w", pady=(0, 16))
        label(sidebar, t("ui.adapter"), muted=True).pack(anchor="w")
        self.port_box = ttk.Combobox(sidebar, textvariable=self.port, width=23, state="readonly")
        self.port_box.pack(fill="x", pady=(6, 8))
        self.refresh_btn = ttk.Button(sidebar, text=t("ui.refresh"), command=self.refresh_ports)
        self.refresh_btn.pack(anchor="w")
        identity = label(sidebar, variable=self.identity, muted=True)
        identity.configure(wraplength=208)
        identity.pack(fill="x", pady=(16, 24))
        label(sidebar, t("ui.target_ecu"), muted=True).pack(anchor="w", pady=(0, 6))
        device = label(sidebar, t("app.device"))
        device.configure(wraplength=208)
        device.pack(fill="x", pady=(0, 20))
        ttk.Button(sidebar, text=t("ui.wiring"),
                   command=lambda: self.help_window(open_tab=1)).pack(anchor="w")
        location = label(sidebar, t("ui.files_location"), muted=True)
        location.configure(wraplength=208)
        location.pack(side="bottom", fill="x", pady=(20, 0))

        main = panel(body)
        main.grid(row=0, column=1, sticky="nsew")
        label(main, t("offline.title" if offline else "ui.operation"), size=17,
              bold=True).pack(anchor="w", pady=(0, 12))
        selectors = tk.Frame(main, bg=T["surface"])
        selectors.pack(fill="x", pady=(0, 10))
        self.read_btn = ttk.Radiobutton(selectors, text=t("ui.read_tab"), value="read",
                                       variable=self.operation, style="Workspace.Toolbutton",
                                       command=self.select_operation)
        self.read_btn.pack(side="left", padx=(0, 10), ipadx=8, ipady=6)
        self.write_btn = ttk.Radiobutton(selectors, text=t("ui.write_tab"), value="write",
                                        variable=self.operation, style="Workspace.Toolbutton",
                                        command=self.select_operation)
        self.write_btn.pack(side="left", ipadx=8, ipady=6)
        if offline:
            selectors.pack_forget()
            self.read_btn.state(["disabled"])
            self.write_btn.state(["disabled"])
        note = label(main, variable=self.operation_note, muted=True)
        note.configure(wraplength=650)
        note.pack(fill="x", pady=(0, 12))

        self.image_panel = tk.Frame(main, bg=T["surface_alt"], padx=14, pady=12)
        self.image_panel.pack(fill="x", pady=(0, 12))
        self.image_title = label(self.image_panel, t("ui.output_file"), muted=True)
        self.image_title.pack(anchor="w")
        self.compare_btn = ttk.Button(self.image_panel, text=t("ui.hash_compare"),
                                      command=self.compare_files)
        self.compare_btn.pack(side="right", padx=(8, 0))
        file_info = label(self.image_panel, variable=self.file_info, bold=True)
        file_info.configure(wraplength=600)
        file_info.pack(fill="x", pady=(5, 0))
        self.write_fields = tk.Frame(self.image_panel, bg=T["surface_alt"])
        self.path_entry = ttk.Entry(self.write_fields, textvariable=self.path, width=24)
        self.path_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.pick_btn = ttk.Button(self.write_fields, text=t("ui.choose"), command=self.pick)
        self.pick_btn.pack(side="right")

        self.write_settings = tk.Frame(main, bg=T["surface"])
        modes = tk.Frame(self.write_settings, bg=T["surface"])
        modes.pack(fill="x")
        label(modes, t("ui.mode_frame")).pack(side="left", padx=(0, 10))
        self.reliable_btn = ttk.Radiobutton(modes, variable=self.mode, value="reliable",
                                           text=t("ui.reliable_short"),
                                           command=self.update_operation)
        self.reliable_btn.pack(side="left", padx=(0, 12))
        self.fast_btn = ttk.Radiobutton(modes, variable=self.mode, value="fast",
                                       text=t("ui.fast_short"), command=self.update_operation)
        self.fast_btn.pack(side="left")
        self.mode_note = label(self.write_settings, muted=True)
        self.mode_note.configure(wraplength=600)
        self.mode_note.pack(fill="x", pady=(4, 6))
        self.resume_btn = ttk.Checkbutton(self.write_settings, variable=self.resume,
                                         text=t("ui.resume_check"), command=self.toggle_record)
        self.resume.trace_add("write", self.resume_changed)
        self.resume_btn.pack(anchor="w", pady=(0, 4))

        self.summary_frame = tk.Frame(main, bg=T["surface"])
        self.summary_frame.pack(fill="x", pady=(6, 12))
        self.summary = tk.StringVar()
        summary = label(self.summary_frame, variable=self.summary, muted=True)
        summary.configure(wraplength=600)
        summary.pack(fill="x")
        tk.Frame(main, bg=T["rule"], height=1).pack(fill="x", pady=(0, 12))
        if not offline:
            label(main, t("ui.progress"), size=12, bold=True).pack(anchor="w", pady=(0, 6))
        self.status_label = label(main, variable=self.status)
        self.status_label.configure(wraplength=600)
        self.status_label.pack(fill="x", pady=(0, 10))
        self.bar = ttk.Progressbar(main, mode="determinate", maximum=100)
        self.bar.pack(fill="x", pady=(0, 12))
        actions = tk.Frame(main, bg=T["surface"])
        actions.pack(fill="x")
        self.start_btn = ttk.Button(actions, command=self.start_operation,
                                    style="Workspace.Primary.TButton")
        self.start_btn.pack(side="left", ipadx=12, ipady=6)
        ttk.Button(actions, text=t("ui.open_log"), command=self.show_log).pack(side="right")
        self.history_btn = ttk.Button(actions, text=t("record.button"), command=self.history)
        self.history_btn.pack(side="right", padx=6)
        if offline:
            self.start_btn.pack_forget()
            self.bar.pack_forget()
            self.history_btn.pack_configure(side="left")
        self.saved_row = tk.Frame(main, bg=T["surface"])
        self.saved_btn = ttk.Button(self.saved_row, command=self.reveal_saved)
        self.saved_btn.pack(side="left", padx=(0, 8))
        self.saved_name = tk.StringVar()
        self.saved_entry = ttk.Entry(self.saved_row, textvariable=self.saved_name, state="readonly")
        self.saved_entry.pack(side="left", fill="x", expand=True)
        self._input_controls = [self.read_btn, self.write_btn, self.start_btn, self.port_box,
                                self.refresh_btn, self.path_entry, self.pick_btn, self.reliable_btn,
                                self.fast_btn, self.resume_btn, self.history_btn]
        self.path.trace_add("write", lambda *_: self.update_operation())
        self.port.trace_add("write", lambda *_: self.port_changed())
        self.update_operation()

        # Keep the real log widget alive while its window is hidden: event handling,
        # copying and saving all use this one buffer; closing it never loses evidence.
        root.update_idletasks()        # map the workspace before creating a hidden native window
        self._log_window = tk.Toplevel(root)
        self._log_window.withdraw()
        self._log_window.title(t("ui.log_title"))
        self._log_window.geometry("900x430")
        self._log_window.protocol("WM_DELETE_WINDOW", self._log_window.withdraw)
        logbar = ttk.Frame(self._log_window, padding=10)
        logbar.pack(fill="x")
        ttk.Label(logbar, text=t("ui.log")).pack(side="left")
        ttk.Button(logbar, text=t("ui.copy"), command=self.copy_log).pack(side="right")
        ttk.Button(logbar, text=t("ui.save_as"), command=self.save_log).pack(side="right", padx=6)
        ttk.Button(logbar, text=t("ui.clear"), command=self.clear_log).pack(side="right")
        self.log = tk.Text(self._log_window, height=15, wrap="none", font=(MONO_FAMILY, 9),
                           undo=False, exportselection=True, bg=T["surface"], fg=T["ink"],
                           insertbackground=T["ink"], highlightthickness=1,
                           highlightbackground=T["edge"], highlightcolor=T["edge"], borderwidth=0)
        self.log.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.log.bind("<Key>", self._readonly_keys)
        self.log_menu = self.build_log_menu()

        # ...and written to a file as it goes, so a support question needs no copying at
        # all and a crash mid-write does not take the evidence with it
        # Held open, not reopened per line.  The worker thread shares the GIL with this
        # one, and this protocol is measurably sensitive to pauses -- opening and closing
        # a file for every one of the hundreds of retry messages a write produces is
        # exactly the kind of self-inflicted latency that makes the link look worse.
        # The engine drops a few diagnostics relative to the working directory (a failed
        # one-shot read saves its raw capture there), and for a bundle launched from a
        # desktop that directory is the filesystem root.  Moving there once fixes the whole
        # class rather than each call site.
        try:
            os.chdir(self.outdir)
        except Exception:
            pass
        self.logfile = os.path.join(self.outdir, "openm74_log.txt")
        try:
            self.logfh = io.open(self.logfile, "a", encoding="utf-8")
        except Exception:
            self.logfh = None
        # Say where, always.  "Somewhere sensible" is not an answer when the file in
        # question may be the only copy of someone's firmware.  Once per session, though:
        # rebuild() re-runs __init__ to change language or appearance and carries the old
        # log across, so saying it unconditionally added a duplicate line on every switch.
        if not getattr(self, "_said_where", False):
            beside = app_dir()
            self.say(t("st.files_here" if beside and os.path.abspath(beside) ==
                       os.path.abspath(self.outdir) else "st.files_elsewhere", self.outdir))
            self._said_where = True

        # The one destructive click that was unguarded.  Everything else checks `busy` --
        # re-runs, language, appearance -- while the close button killed a daemon thread
        # mid-erase without a word.  A user whose window looks stuck reaches for it first.
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.refresh_ports()
        # Held so a rebuild can cancel it.  Re-running __init__ without this
        # leaves the previous loop alive and two drains race for the queue.
        self._drain_id = self.root.after(80, self.drain)

    def history(self, *, writes_only=False):
        if self.busy or self._closing:
            return
        window = getattr(self, "_history", None)
        if window is not None and window.winfo_exists():
            window.destroy()
        self._history = RecordWindow(self, FileComparison, writes_only=writes_only)
        return self._history

    def toggle_record(self):
        if self.resume.get():
            # Closing the chooser without selecting a record must leave resume off.
            self.resume.set(False)
            self.history(writes_only=True)

    def resume_changed(self, *_):
        if not self.resume.get():
            self.record_selection = None
        label = t("ui.resume_check")
        if self.record_selection:
            key = os.path.basename(self.record_selection[0])[len(job_record.PREFIX):][:8]
            label = t("record.attached", key) + " · " + t("record.clear")
        self.resume_btn.configure(text=label)

    def select_record(self, selection, path):
        self.record_selection = selection
        self.operation.set("write")
        self.path.set(path)
        self.resume.set(True)
        self.update_operation()

    def show_log(self):
        self._log_window.deiconify()
        self._log_window.lift()

    def select_operation(self):
        if self.busy or self._closing:
            return
        self.update_operation()

    def update_operation(self):
        writing = self.operation.get() == "write"
        self.operation_note.set(t("ui.write_description" if writing else "ui.read_description"))
        file_label = "ui.last_read_path" if self.read_output else "ui.output_file"
        self.image_title.configure(text=t("ui.image_file" if writing else file_label))
        self.start_btn.configure(text=t("ui.write_btn" if writing else "ui.read_btn"))
        if writing:
            self.write_fields.pack(fill="x", pady=(10, 0))
            self.write_settings.pack(fill="x", before=self.summary_frame)
            path = self.path.get()
            signature, problem = inspect_image_path(path)
            key = signature if signature and signature[3] == K.FLASH_SIZE else None
            if key != self._preview_key:
                self._preview_key, self._preview_result, self._preview_image = key, None, None
            if signature is None:
                self.file_info.set(t(problem))
            elif key is None:
                self.file_info.set(t("dl.wrong_size", K.FLASH_SIZE, signature[3]))
            else:
                details = t("ui.image_details", os.path.basename(path), signature[3] // 1024)
                verdict = checksum_preview_text(self._preview_result or "ui.file_checksum_busy")
                self.file_info.set(details + "\n" + verdict)
            if not self.busy:
                self.start_btn.state(["disabled" if key and not self._preview_result
                                      else "!disabled"])
            self.mode_note.configure(text=t("ui.mode_fast" if self.mode.get() == "fast"
                                            else "ui.mode_reliable"))
            self.summary.set(t("ui.backup_note") + " " + self.outdir)
        else:
            if not self.busy:
                self.start_btn.state(["!disabled"])
            self.write_fields.pack_forget()
            self.write_settings.pack_forget()
            self.file_info.set(self.read_output or t("ui.output_before_read"))
            self.summary.set(t("ui.read_summary"))
        if self.offline:
            self.write_settings.pack_forget()
            self.start_btn.state(["disabled"])
            self.operation_note.set(t("offline.files"))
            self.summary.set(t("offline.records", self.record_dir or self.outdir))

    def start_preview(self):
        if (self.operation.get() != "write" or self._preview_key is None or self._preview_busy
                or self._preview_result or self._closing):
            return
        # Capture the queue too: a language/theme rebuild creates a new Tk view.
        key, output = self._preview_key, self.q
        self._preview_busy = True

        def check():
            try:
                result, image = inspect_write_image(key[0])
            except Exception:
                result, image = "ui.file_checksum_read_error", None
            output.put(("file-preview", (key, result, image)))

        threading.Thread(target=check, daemon=True).start()

    def start_operation(self):
        if self.offline or self.busy or self._closing:
            return
        if self.operation.get() == "write":
            self.do_write()
        else:
            self.do_read()

    @staticmethod
    def _readonly_keys(event):
        """Read-only without disabling: let copy and navigation through, block edits."""
        allowed = ("Left", "Right", "Up", "Down", "Home", "End", "Prior", "Next")
        # A keysym follows the KEYBOARD LAYOUT: with a Russian layout active the C key
        # reports `cyrillic_es`, not `c`, so matching on the letter alone silently disables
        # copy for exactly the audience the Russian catalogue exists for.  The control
        # character in event.char is layout-independent, which is why it is checked too.
        # (tools/check_gui_platform.py cannot catch this: event_generate("<Control-c>")
        # forces the keysym to `c` no matter what layout is installed.)
        if event.state & COPY_MODS and (
                event.keysym.lower() in ("c", "a", "insert", "cyrillic_es", "cyrillic_ef")
                or event.char in ("\x03", "\x01")):
            return None                      # Ctrl+C / Ctrl+A, or Cmd+C / Cmd+A on macOS
        if event.keysym in allowed:
            return None
        return "break"

    def set_window_icon(self, root):
        """The icon the window manager and the taskbar show.

        Separate from the one baked into the executable: that one is what the FILE looks
        like, this one is what the running WINDOW looks like, and on Linux and Windows they
        come from different places.  Kept on self because Tk holds only a weak reference to
        an image -- a PhotoImage dropped on the floor here leaves the window iconless a
        moment later, which is a confusing bug to meet.

        Silent on failure by design: an application that will not open because it could not
        find a picture would be a poor trade.
        """
        try:
            png = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "icons", "openm74.png")
            if os.path.exists(png):
                self._icon = tk.PhotoImage(file=png)     # Tk 8.6+ reads PNG natively
                root.iconphoto(True, self._icon)
        except Exception:
            pass

    def toggle_force_ecu(self):
        """Turn the identity check off, once, after saying what it is for.

        Deliberately NOT remembered between runs.  Everything else this window remembers --
        language and appearance -- is a preference; this is a suspended safety check,
        and a suspended safety check that quietly survives a restart is one nobody
        reconsiders.  It lasts until the program is closed, and the log says so."""
        if not self.force_ecu.get():
            self.say(t("st.force_off"))
            return
        if not messagebox.askyesno(t("dlg.force_title"), t("dlg.force_body"),
                                   icon="warning", default="no"):
            self.force_ecu.set(False)
            return
        self.say(t("st.force_on"))

    def build_log_menu(self):
        """Right-click on the log: copy, select all, save, clear.

        Every one of these is already a button under the log, so this adds no capability --
        it adds the gesture people reach for first.  Right-clicking a text pane and getting
        nothing reads as a dead pane, and the one thing a person is most likely to want from
        this window is the text in it, to paste into a question about their ECU.

        Button-3 everywhere, plus Button-2 on macOS: a one-button trackpad sends the
        Control-click through as Button-2 there, so binding only Button-3 leaves the menu
        unreachable on the platform with the fewest mouse buttons.
        """
        m = tk.Menu(self.root, tearoff=0, **menu_colors())
        m.add_command(label=t("ui.copy"), command=self.copy_log)
        m.add_command(label=t("menu.select_all"), command=self.select_all_log)
        m.add_separator()
        m.add_command(label=t("ui.save_as"), command=self.save_log)
        m.add_command(label=t("ui.clear"), command=self.clear_log)
        for seq in ("<Button-3>", "<Button-2>") if sys.platform == "darwin" else ("<Button-3>",):
            self.log.bind(seq, self._popup_log_menu)
        return m

    def _popup_log_menu(self, event):
        try:
            self.log_menu.tk_popup(event.x_root, event.y_root)
        finally:
            # Documented requirement of tk_popup on X11: without it the menu keeps the
            # pointer grabbed and the rest of the window stops responding to clicks.
            self.log_menu.grab_release()
        return "break"

    def select_all_log(self):
        self.log.tag_add("sel", "1.0", "end-1c")
        self.log.focus_set()

    def copy_log(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.log.get("1.0", "end-1c"))
        self.status.set(t("st.copied"))

    def save_log(self):
        p = filedialog.asksaveasfilename(defaultextension=".txt",
                                         initialfile="openm74_log.txt",
                                         initialdir=self.outdir,
                                         filetypes=[(t("ui.text_files"), "*.txt")])
        if p:
            with io.open(p, "w", encoding="utf-8") as f:
                f.write(self.log.get("1.0", "end-1c"))
            self.status.set(t("st.saved", p))

    def clear_log(self):
        self.log.delete("1.0", "end")

    # --- helpers ------------------------------------------------------------
    def on_close(self):
        """Keep the event loop alive until the engine has closed its transport.

        No deadline can prove a sector has finished. A slow erase or a transport stall
        must not turn the window's close button into an implicit process kill.
        """
        if self._closing:
            return
        # The worker may already have posted its verdict while drain() is waiting
        # for the next Tk tick. There is nothing left to cancel in that interval.
        if self.busy and self._worker.is_alive():
            title = "dl.quit_title" if self.last_was_write else "dl.quit_read_title"
            body = "dl.quit_body" if self.last_was_write else "dl.quit_read_body"
            if not messagebox.askokcancel(t(title), t(body)):
                return
        self._closing = True
        # The modal dialog runs Tk callbacks. Recheck after it returns.
        if self.busy and self._worker.is_alive():
            if self.last_was_write:
                self.session.request_stop()
            self.status.set(t("st.stopping" if self.last_was_write else "st.waiting_read"))
        self._poll_close()

    def _poll_close(self):
        # busy stays set until drain() has consumed the final log and verdict. The
        # thread check also covers the interval between queuing "done" and returning.
        if self.busy or (self._worker is not None and self._worker.is_alive()):
            self.root.after(80, self._poll_close)
            return
        try:
            if self.logfh:
                self.logfh.close()
        except OSError:
            pass
        self.root.destroy()

    def build_menu(self, root):
        """A real menu bar: the system one on macOS, an in-window one elsewhere.

        Tk maps a menu attached to the root window onto whatever the platform's own menu bar
        is, which on macOS is the strip along the top of the screen.  That is where settings
        belong on every platform this ships to -- and it is why the language picker is no
        longer a combobox wedged into the header, where it competed for width with the line
        identifying the ECU and had to be read before it could be used.
        """
        # tearoff=0 on the BAR as well as on every menu under it.  Tk's default for tearOff
        # is 1 on X11 and 0 on Aqua and Windows, so leaving it off costs nothing on the two
        # platforms this was developed on and puts a dashed "tear this off" entry at the
        # front of the menu bar on the third.  Caught by tools/check_gui_platform.py running
        # under a Linux X server, which is the entire reason that file exists.
        # X11 draws menus itself and misses style_chrome, which only reaches ttk widgets;
        # empty on macOS and Windows, where the platform's own menu colours are the right
        # ones and overriding them would make this program disagree with every other.
        mc = menu_colors()
        bar = tk.Menu(root, tearoff=0, **mc)

        view = tk.Menu(bar, tearoff=0, **mc)
        lang_menu = tk.Menu(view, tearoff=0, **mc)
        self.lang = tk.StringVar(value=i18n.get_lang())
        for code in i18n.LANGS:
            # Each language is named in ITSELF and never translated: someone looking for
            # their language in a window they cannot read is looking for a word they know.
            lang_menu.add_radiobutton(label=LANG_NAMES[code], value=code,
                                      variable=self.lang, command=self.change_lang)
        view.add_cascade(label=t("menu.language"), menu=lang_menu)

        theme_menu = tk.Menu(view, tearoff=0, **mc)
        self.theme = tk.StringVar(value=load_config().get("theme") or "auto")
        for value, key in (("auto", "menu.theme_auto"), ("light", "menu.theme_light"),
                           ("dark", "menu.theme_dark")):
            theme_menu.add_radiobutton(label=t(key), value=value, variable=self.theme,
                                       command=self.change_theme)
        view.add_cascade(label=t("menu.theme"), menu=theme_menu)
        bar.add_cascade(label=t("menu.view"), menu=view)

        # The danger zone gets its own menu rather than hiding in View.  A setting that can
        # ruin somebody's ECU should not sit one line below the colour scheme.
        adv = tk.Menu(bar, tearoff=0, **mc)
        self.force_ecu = tk.BooleanVar(value=False)
        adv.add_checkbutton(label=t("menu.force_ecu"), variable=self.force_ecu,
                            command=self.toggle_force_ecu)
        if not self.offline:
            bar.add_cascade(label=t("menu.advanced"), menu=adv)

        helpm = tk.Menu(bar, tearoff=0, name="help", **mc)
        helpm.add_command(label=t("ui.help_btn"), command=self.help_window)
        bar.add_cascade(label=t("menu.help"), menu=helpm)

        root.config(menu=bar)
        self.menubar = bar

    def change_theme(self):
        """Switch palette.  Same rebuild as a language change, for the same reason."""
        if self.busy or self._closing:
            self.theme.set(load_config().get("theme") or "auto")
            return
        save_config(theme=self.theme.get())
        self.rebuild()

    def change_lang(self, _event=None):
        """Switch language, remember it, and rebuild the window in the new one.

        A rebuild rather than a re-label: every widget takes its text at construction, and
        so do the two drawings, which are canvases full of positioned items rather than
        anything with a `text` property to update.  Chasing every string would be a second
        place for a string to live, and the one that got missed would be the one nobody
        noticed.  Rebuilding has one cost -- the log widget is recreated -- so its contents
        are carried across; the file on disk was never interrupted anyway."""
        want = self.lang.get()
        if want not in i18n.LANGS or want == i18n.get_lang():
            return
        if self.busy or self._closing:      # never re-lay the window out mid-flash
            self.lang.set(i18n.get_lang())
            return
        i18n.set_lang(want)
        save_config(lang=want)
        self.rebuild()

    def rebuild(self):
        """Tear the window down and put it back up in the current language."""
        text = self.log.get("1.0", "end-1c")
        geometry = self.root.geometry()
        selection = (self.operation.get(), self.path.get(), self.port.get(),
                     self.mode.get(), self.resume.get(), self.record_selection,
                     self.read_output, self._saved_file)
        log_visible = self._log_window.state() != "withdrawn"
        try:
            self.root.after_cancel(self._drain_id)
        except Exception:
            pass
        if self.logfh:
            try:
                self.logfh.close()
            except Exception:
                pass
        for w in self.root.winfo_children():
            w.destroy()
        self.__init__(self.root, offline=self.offline, record_dir=self.record_dir)
        self.root.geometry(geometry)
        (operation, path, port, mode, resume, self.record_selection,
         self.read_output, self._saved_file) = selection
        self.operation.set(operation)
        self.path.set(path)
        self.port.set(port)
        self.mode.set(mode)
        self.resume.set(resume)
        self.update_operation()
        self.display_saved()
        if log_visible:
            self.show_log()
        if text.strip():
            self.log.insert("end", text)
            self.log.see("end")

    def remember_saved(self, ev, label):
        path = ev.get("path")
        if isinstance(path, str) and path:
            signature = image_signature(os.path.abspath(path))
            if signature and signature[3] == ev.get("bytes"):
                self._saved_file = label, signature

    def compare_files(self):
        path = ""
        if self.operation.get() == "write":
            selected = self.path.get()
            path = os.path.abspath(selected) if selected else ""
        elif self._saved_file:
            label, signature = self._saved_file
            if label in ("ui.folder_dump", "ui.folder_partial"):
                if image_signature(signature[0]) != signature:
                    messagebox.showerror(t("app.title"), t("ui.saved_missing", signature[0]))
                    return
                path = signature[0]
        existing = getattr(self, "_comparison", None)
        second = ""
        if existing is not None and existing.winfo_exists():
            if existing.workspace_source == path:
                existing.invalidate_if_changed()
                existing.deiconify()
                existing.lift()
                return
            second = existing.paths[1].get()
            existing.destroy()
        self._comparison = FileComparison(self.root, path, second)

    def display_saved(self):
        if self._saved_file is None:
            self.saved_row.pack_forget()
            return
        label, signature = self._saved_file
        self.saved_name.set(signature[0])
        self.saved_entry.xview_moveto(1.0)
        self.saved_btn.configure(text=t(label))
        self.saved_row.pack(fill="x", pady=(7, 0))

    def reveal_saved(self):
        if self.busy or not self._saved_file:
            return
        _, signature = self._saved_file
        path = signature[0]
        if image_signature(path) != signature:
            self._saved_file = None
            self.display_saved()
            messagebox.showerror(t("app.title"), t("ui.saved_missing", path))
            return
        try:
            process = reveal_file(path)
        except OSError as exc:
            messagebox.showerror(t("app.title"), t("ui.folder_failed", path, str(exc)))
            return
        if sys.platform != "win32":
            def check_launch():
                result = process.poll()
                if result is None:
                    self.root.after(200, check_launch)
                elif result:
                    messagebox.showerror(t("app.title"), t("ui.folder_failed", path, str(result)))
            self.root.after(200, check_launch)

    def port_changed(self):
        if self.offline:
            return
        self.identity.set(t("ui.ecu_unchecked"))
        if self.port_name() and self.status.get() in (t("st.no_adapter"), t("st.pick_port")):
            self.status.set(t("st.ready"))

    def refresh_ports(self):
        """List the ports, adapters first, and never guess a non-adapter into the box.

        Picking ports[0] blind was worse than picking nothing: on macOS the first entry is
        usually Bluetooth-Incoming-Port or debug-console, the run then fails its handshake,
        and the verdict pipeline confidently tells the user their +12 V reached A4/B2 in the
        wrong order -- sending someone off to rewire a bench that was never wrong.
        """
        if self.offline:
            self.port_box.state(["disabled"])
            self.refresh_btn.state(["disabled"])
            self.identity.set(t("offline.info"))
            self.status.set(t("offline.status"))
            return
        try:
            from serial.tools import list_ports
            found = list(list_ports.comports())
        except Exception:
            found = []

        def rank(p):
            if (p.vid, p.pid) == K.FTDI_VIDPID:
                return 0                      # the adapter this tool is built around
            return 1 if p.vid else 2          # then any USB serial device, then the rest

        found.sort(key=rank)
        ports = ["%s  %s" % (p.device, p.description) for p in found]
        self.port_box["values"] = ports
        current = self.port.get()
        if current and current not in ports:
            self.port.set("")                 # the chosen adapter was unplugged
            current = ""
        if ports and not current and found and rank(found[0]) < 2:
            self.port.set(ports[0])           # only when it actually looks like an adapter
        if not self.port.get():
            self.status.set(t("st.pick_port" if ports else "st.no_adapter"))

    def pick(self):
        p = filedialog.askopenfilename(filetypes=[(t("ui.image_files"), "*.bin"),
                                                  (t("ui.all_files"), "*.*")])
        if p:
            self.path.set(p)

    LOG_LIMIT = 4000                            # lines kept on screen; the file keeps all

    def say(self, text):
        self.log.insert("end", text)
        # trimming matters: a full write emits thousands of lines, and inserting into an
        # ever-growing Text with autoscroll gets slower exactly when timing matters most
        if int(self.log.index("end-1c").split(".")[0]) > self.LOG_LIMIT:
            self.log.delete("1.0", "%d.0" % (self.LOG_LIMIT // 4))
        self.log.see("end")
        if self.logfh:
            try:
                self.logfh.write(text)
                self.logfh.flush()              # survive a crash mid-write
            except Exception:
                pass                            # a log we cannot write must not stop work

    def port_name(self):
        if self.offline:
            return ""
        return self.port.get().split()[0] if self.port.get() else ""

    def power_cycle_prompt(self):
        """The 'insert disk 2' moment.  The ROM loader only arms on a real power-on
        reset and autobauds once, so polling for it would burn the very thing we are
        waiting for -- asking plainly is both simpler and more reliable."""
        return messagebox.askokcancel(t("dl.power_title"), t("dl.power_body"))

    # --- running the real tool ---------------------------------------------
    def write_settings_snapshot(self):
        return (self.operation.get(), self.port_name(), self.mode.get(), self.resume.get(),
                self.force_ecu.get(), self.record_selection, self.outdir)

    def write_file_unchanged(self, reviewed):
        if self.write_settings_snapshot() != reviewed.settings:
            messagebox.showerror(t("app.title"), t("ui.settings_changed"))
            return False
        path = self.path.get()
        if image_signature(path) == reviewed.signature:
            try:
                if read_write_image(path) == reviewed.image:
                    if self.resume.get():
                        try:
                            checked_record(self.record_selection, reviewed.image)
                        except job_record.RecordError as exc:
                            messagebox.showerror(t("ui.blocking"), job_report.reason(exc.code))
                            return False
                    _, error = storage_preflight(reviewed.settings[-1])
                    if error:
                        messagebox.showerror(t("ui.blocking"), error)
                    return error is None
            except (OSError, ValueError):
                pass
        self._preview_key = self._preview_result = self._preview_image = None
        self.update_operation()
        messagebox.showerror(t("app.title"), t("ui.file_changed"))
        return False

    def run(self, argv, title, read_output=None, reviewed=None):
        if self.offline or self.busy or self._closing:
            return
        if not self.port_name():
            messagebox.showerror(t("app.title"), t("dl.no_adapter"))
            return
        if read_output is not None:
            target = os.path.realpath(read_output)
            directory = os.path.dirname(target)
            _, error = storage_preflight(directory)
            if os.path.exists(target) and (not os.path.isfile(target)
                                           or not os.access(target, os.W_OK)):
                error = t("ui.read_target_blocked", target)
            if error:
                messagebox.showerror(t("ui.blocking"), error)
                return
        if not self.power_cycle_prompt():
            return
        if reviewed is not None and not self.write_file_unchanged(reviewed):
            return
        if read_output is not None:
            self.read_output = read_output
            self.update_operation()
        self._saved_file = None
        self.display_saved()
        self.busy = True
        for b in self._input_controls:
            b.state(["disabled"])
        self.identity.set(t("ui.ecu_unchecked"))
        self.bar["value"] = 0
        self.job = K.JobEvidence("write" if self.last_was_write else "read", self.mode.get())
        self.session = K.Session()
        if reviewed is not None:
            self.session.reviewed_flash = (reviewed.signature[0], reviewed.image)
            self.session.reviewed_record = self.record_selection
        self._evbuf = ""
        self.status.set(title)
        import datetime
        self.say(u"\n===== %s — %s =====\n"
                 % (title, datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        self._worker = threading.Thread(target=self.worker, args=(argv,), daemon=False)
        self._worker.start()

    def worker(self, argv):
        """Run the CLI's own main() so the button cannot drift from the terminal.

        Separate queue-backed streams carry JSON events and the human log. They are
        passed directly to the engine, so unrelated threads keep their own process streams.
        This front end reads events instead of parsing prose."""
        class Pipe(io.TextIOBase):
            def __init__(self, q, tag):
                self.q, self.tag = q, tag

            def write(self, s):
                if s:
                    self.q.put((self.tag, s))
                return len(s)

            def flush(self):
                pass

        code = 0
        try:
            # main() RETURNS the status; it does not raise.  Dropping the return value left
            # `code` at 0 for every failure signalled that way -- which is most of them --
            # so the `died` guard below, whose comment says a nonzero status is a failure
            # whatever the events said, could never fire.  exit_status() is the same
            # normaliser the console entry point uses, so the button and the terminal agree.
            code = K.main(argv[1:], log=Pipe(self.q, "log"),
                          events=Pipe(self.q, "event"), session=self.session)
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
            if isinstance(e.code, str):
                self.q.put(("log", e.code + "\n"))
        except Exception as e:
            code = 1
            self.q.put(("log", t("dl.error", e)))
        finally:
            self.q.put(("done", code))

    def drain(self):
        """Move the worker's log into the widget and its EVENTS into the progress bar."""
        # Batch everything waiting into ONE widget update per tick instead of one per
        # line, for the same reason the log file is held open: the worker is on the other
        # side of the GIL and this loop must not become the thing that slows it down.
        chunks, events, done = [], [], None
        try:
            while True:
                tag, payload = self.q.get_nowait()
                if tag == "file-preview":
                    key, result, image = payload
                    self._preview_busy = False
                    if key == self._preview_key:
                        self._preview_result, self._preview_image = result, image
                        self.update_operation()
                elif tag == "done":
                    done = payload
                elif tag == "event":
                    events.append(payload)
                else:
                    chunks.append(payload)
        except queue.Empty:
            pass
        try:
            if chunks:
                self.say("".join(chunks))
            if events:
                # events can split across writes, so keep the tail until its newline arrives
                self._evbuf += "".join(events)
                lines = self._evbuf.split("\n")
                self._evbuf = lines.pop()
                for line in lines:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        self.on_event(json.loads(line))
                    except Exception:
                        # ANY failure, not just unparseable JSON.  An event with a string
                        # where a number belongs raises TypeError deep in on_event, and this
                        # used to escape the callback entirely -- Tk then never reschedules
                        # the pump, so the window freezes with the buttons disabled, the
                        # verdict never arrives, and the log stops updating mid-write.  The
                        # help tells a user with a frozen progress bar to unplug the USB
                        # cable, which would abort a write that was in fact proceeding
                        # perfectly well in the worker thread.  One malformed line must cost
                        # one line, so it is shown verbatim and the loop carries on.
                        self.say(line + "\n")
            if done is not None:
                self.finish(done)
                self.display_saved()
            self.start_preview()
        finally:
            # In a finally, always: the pump rescheduling itself on the last line of the
            # body means any escape from that body stops it forever.
            self._drain_id = self.root.after(80, self.drain)

    # What the progress bar should call each operation while it is running
    # Keys, not strings: resolved when an event is rendered, so switching language
    # changes what the next event says without rebuilding anything.
    OP_LABEL = {"read": "op.read", "backup": "op.backup",
                "verify": "op.verify", "write": "op.write"}
    STAGE_LABEL = {
        "handshake": "sg.handshake", "handoff": "sg.handoff",
        "calibrated": "sg.calibrated", "backup": "sg.backup",
        "backup-saved": "sg.backup_saved", "writing": "sg.writing",
        "verifying": "sg.verifying", "power-cycled": "sg.power_cycled",
    }

    def on_event(self, ev):
        """One machine event.  No prose is parsed here, and that is the entire point."""
        kind = ev.get("event")
        if isinstance(getattr(self, "job", None), K.JobEvidence):
            self.job.observe(kind, ev)
        if kind == "progress":
            done, total = ev.get("done", 0), ev.get("total", 0) or 1
            pct = 100.0 * done / total
            self.bar["value"] = pct
            what = t(self.OP_LABEL.get(ev.get("op"), ev.get("op", "")))
            if ev.get("unit") == "sectors":
                tail = t("pr.retries", ev["retries"]) if "retries" in ev else u""
                self.status.set(t("pr.sectors", what, done, total, tail, self._eta(ev)))
            else:
                self.status.set(t("pr.bytes", what, pct, done // 1024, total // 1024,
                                  self._eta(ev)))
        elif kind == "stage":
            if ev.get("stage") == "identity":
                self.identity.set(t("ui.ecu_checked" if ev.get("ok") else
                                    "ui.ecu_overridden" if ev.get("forced") else
                                    "ui.ecu_refused"))
            if ev.get("stage") == "backup-saved" and ev.get("path"):
                self.say(t("st.backup_at", ev["path"]))
                self.remember_saved(ev, "ui.folder_backup")
            if ev.get("stage") == "rom-checksum":
                self.say(t("st.rom_ok", self._rom_label(ev)) + u"\n")
            key = self.STAGE_LABEL.get(ev.get("stage"))
            if ev.get("ok") is False:
                key = None            # a stage that failed must not announce that it worked
            if key:
                self.status.set(t(key))
            self.bar["value"] = 0 if ev.get("stage") in ("backup", "writing", "verifying") \
                else self.bar["value"]
        elif kind == "problem":
            # The engine calls this kind "unmapped" and reports how many bytes of the image
            # could not be stored in `image_bytes`.  This branch matched "unwritable" and
            # read a field called `matches_image`, neither of which is emitted anywhere --
            # so it was dead, and a whole-image write silently dropped the one warning this
            # project's charter says must never be dropped.  It fires on EVERY full write,
            # because the device-reserved sector at 0xC0F000 is inside --flash's range.
            k = ev.get("kind")
            if k == "unmapped":
                self.say(t("st.unwritable", ev.get("addr", 0))
                         + (t("st.unwritable_bad") if ev.get("image_bytes") else u"")
                         + u"\n")
            elif k == "protection":
                self.say(t("st.protection_installed", ev.get("addr", 0)) + u"\n")
            elif k == "link_below_target":
                self.say(t("st.link_below_target") + u"\n")
            elif k == "rom_checksum":
                # The verdict that decides whether the car comes back with P0601 lit.  The
                # log says it in English; the window has to say it in the user's language.
                if ev.get("scheme") == "i414da01-stock":
                    self.say(t("ui.preproduction_sum", ev["stored"], ev["computed"]) + "\n")
                elif ev.get("field") is None:
                    self.say(t("st.rom_unchecked", self._rom_label(ev)) + u"\n")
                else:
                    self.say(t("st.rom_mismatch", self._rom_label(ev))
                             + t({True: "st.rom_p0601_on", False: "st.rom_p0601_off"}
                                 .get(ev.get("p0601"), "st.rom_p0601_unknown")) + u"\n")
            elif k == "boot_sector_differs":
                # The one problem that changes what the ECU ends up RUNNING: --flash never
                # writes the boot sector, so an image carrying a different one is only
                # partly applied.  Reaching only the log pane meant it could be scrolled
                # past in the language the user may not read.
                self.say(t("st.boot_differs", ev.get("differing", 0)) + u"\n")
        elif kind == "result" and ev.get("what") == "read" and ev.get("sha256"):
            if ev.get("ok") is True:
                self.remember_saved(ev, "ui.folder_dump")
            elif ev.get("short_by", 0) > 0:
                self.remember_saved(ev, "ui.folder_partial")

    @staticmethod
    def _rom_label(ev):
        return t("st.rom_result") if ev.get("result") else ev.get("label", u"")

    @staticmethod
    def _eta(ev):
        eta = ev.get("eta")
        return t("pr.eta", eta // 60, eta % 60) if eta else u""

    def finish(self, code):
        self.busy = False
        for b in self._input_controls:
            b.state(["!disabled"])
        # The worker finishes this immutable decision before posting "done". Views fed
        # a recorded event stream use the same reducer, with no proof about an erase
        # command beyond the events in that stream.
        outcome = self.session.outcome if isinstance(self.session, K.Session) else None
        if outcome is not None and outcome["ok"] and code:
            outcome = self.session.job.finish(code)
        if outcome is None:
            outcome = self.job.finish(code)
        message = K.headline(outcome)
        if self.last_was_write and self.resume.get():
            self.resume.set(False)
        if outcome["ok"]:
            self.bar["value"] = 100
        elif outcome["failure"] and outcome["status"] != "partial_capture":
            why = self._verdict_text(outcome["failure"])
            message += " " + why
        if outcome.get("record_error"):
            message += " " + job_report.reason(outcome["record_error"])
        if outcome.get("read_record_error"):
            message += " " + t("record.read_io")
        self.status.set(message)

    def _verdict_text(self, bad):
        """Turn a failing result event into the sentence the person in front of us needs.

        The engine's message is never shown: it is written for a log, in English, and
        'what do I do now' is a different question from 'what happened'.  Everything here
        comes from the catalogue, so the person reads their own language whatever the
        engine happened to print."""
        if "record." + str(bad.get("reason")) in i18n.STRINGS:
            return job_report.reason(bad["reason"])
        if bad.get("reason") == "operator_stop":
            return t("vd.stopped_untouched" if bad.get("wrote_nothing") else "vd.stopped_partial")
        if bad.get("reason") == "output_is_reference":
            return t("vd.output_is_reference")
        if bad.get("reason") == "output_error":
            return t("vd.output_error")
        for needle, why in WHY:
            if needle.lower() in (bad.get("message") or "").lower():
                return t(why)
        what = bad.get("what")
        if what == "handshake":
            return t("vd.handshake")
        if what == "link":
            return t("vd.link")
        if what == "read":
            return t("vd.read")
        return t("vd.generic")

    # --- operations ---------------------------------------------------------
    def do_read(self):
        if not self.port_name():              # checked BEFORE the save dialog, not after
            messagebox.showerror(t("app.title"), t("dl.no_adapter"))
            return
        out = filedialog.asksaveasfilename(defaultextension=".bin",
                                           initialfile="m74_dump.bin",
                                           initialdir=self.outdir,
                                           filetypes=[(t("ui.image_files"), "*.bin")])
        if not out:
            return
        # The streaming reader cannot change speed mid-session, so its rate is whatever
        # the ROM locks onto at the handshake.  19200 measured zero autobaud misses here
        # and is twice the speed of the safe default; above it the ROM starts missing.
        self.last_was_write = False
        self.run(["openm74", "--port", self.port_name(), "--baud", str(READ_BAUD),
                  "--progress", "json", "--oneshot", "--out", out, "--backup-dir", self.outdir,
                  "--read-record-dir", self.outdir],
                 t("st.reading"), read_output=out)

    def do_write(self):
        try:
            self.review_and_start_write()
        finally:
            # No worker calls finish() after a refused review or cancelled power prompt.
            if not self.busy and self.resume.get():
                self.resume.set(False)

    def review_and_start_write(self):
        p = self.path.get()
        self.update_operation()
        port = self.port_name()
        bdir = self.outdir
        free, storage_error = storage_preflight(bdir)
        blocks, warnings = [], []
        if not port:
            blocks.append(t("dl.no_adapter"))
        if self._preview_key is None:
            blocks.append(self.file_info.get())
        elif self._preview_image is None:
            blocks.append(checksum_preview_text(self._preview_result or "ui.file_checksum_busy"))
        elif self._preview_result != "ui.file_checksum_match":
            warnings.append(checksum_preview_text(self._preview_result))
        continuation = ""
        if self.resume.get() and self._preview_image is not None:
            try:
                record = checked_record(self.record_selection, self._preview_image)
                continuation = ("\n" + t("ui.resume_review") + "\n"
                                + t("record.attached", record["id"])
                                + "\n" + t("record.original") + " · "
                                + record["original_backup"]["path"])
            except job_record.RecordError as error:
                blocks.append(job_report.reason(error.code))
        if storage_error:
            blocks.append(storage_error)
        if self.force_ecu.get():
            warnings.append(t("ui.override_warning"))
        warning_text = ("\n\n" + t("ui.warnings") + "\n" + "\n".join(warnings)) if warnings else ""
        if blocks:
            messagebox.showerror(t("ui.blocking"), "\n".join(blocks) + warning_text)
            if self._preview_result in ("ui.file_checksum_read_error", "ui.image_no_access"):
                self._preview_result = None
                self.update_operation()
            return
        reviewed = WriteReview(self._preview_key, self._preview_image,
                               self.write_settings_snapshot())
        fast = self.mode.get() == "fast"
        if not messagebox.askokcancel(
                t("dl.confirm_title"),
                t("dl.confirm_body", os.path.abspath(p), port,
                  t("dl.mode_fast") if fast else t("dl.mode_reliable"), bdir,
                  t("dl.write_time_fast") if fast else t("dl.write_time_reliable"))
                + continuation
                + "\nSHA-256: " + hashlib.sha256(reviewed.image).hexdigest().upper()
                + "\n" + t("ui.backup_free", free)
                + ("\n" + checksum_preview_text(self._preview_result)
                   if self._preview_result == "ui.file_checksum_match" else "")
                + warning_text + ("\n\n" + t("record.confirm") if continuation else "")):
            return
        if not self.write_file_unchanged(reviewed):
            return
        # Request the backup explicitly, as promised in the confirmation for either mode.
        argv = ["openm74", "--port", port, "--mode", self.mode.get(),
                "--progress", "json", "--backup", "--backup-dir", bdir,
                "--flash", p, "--yes"]
        if self.resume.get():
            argv.extend(["--continue-job", self.record_selection[0], "--confirm-same-ecu"])
        if self.force_ecu.get():
            argv.append("--force-unknown-ecu")
        self.last_was_write = True
        self.run(argv, t("st.writing"), reviewed=reviewed)

    def help_window(self, open_tab=0):
        """One window, a tab per question, and buttons that jump straight to the right
        one.

        Each tab is a single scrolling surface holding the diagram AND the text, so the
        connector drawing scrolls with the words that explain it instead of being pinned
        above a separate scrollbox."""
        existing = getattr(self, "_help", None)
        if existing is not None and existing.winfo_exists():
            existing.deiconify()                  # raise the one that is already open
            existing.lift()
            existing.focus_force()
            return existing
        w = self._help = tk.Toplevel(self.root)
        w.title(t("ui.help_btn") + u" — " + t("app.device"))
        w.geometry("%dx680" % layout()["width"])
        nb = ttk.Notebook(w)
        nb.pack(fill="both", expand=True, padx=8, pady=8)

        for title, body in i18n.help_tabs(t("app.device")):
            tab = ttk.Frame(nb)
            nb.add(tab, text=title)

            # yscrollincrement=1 makes one "unit" exactly one pixel, which is what lets a
            # trackpad's precise deltas move the view by the amount the fingers actually
            # moved instead of a notch at a time.
            canvas = tk.Canvas(tab, highlightthickness=0, yscrollincrement=1,
                               bg=THEME["surface"])
            bar = ttk.Scrollbar(tab, orient="vertical", command=canvas.yview)
            canvas.configure(yscrollcommand=bar.set)
            bar.pack(side="right", fill="y")
            canvas.pack(side="left", fill="both", expand=True)

            inner = tk.Frame(canvas, bg=THEME["surface"])
            canvas.create_window((0, 0), window=inner, anchor="nw")

            def fit(e=None, c=canvas):
                """Keep the scrollregion at least as tall as the viewport.

                When it is SHORTER, Tk centres the content in the window and lets the
                view drift both ways by the leftover -- which is exactly the phantom
                overscroll at the top, equal to the empty space at the bottom."""
                box = c.bbox("all")
                if not box:
                    return
                c.configure(scrollregion=(0, 0, box[2],
                                          max(box[3], c.winfo_height())))
                c.yview_moveto(0.0) if box[3] <= c.winfo_height() else None
            inner.bind("<Configure>", fit)
            canvas.bind("<Configure>", fit)

            if title == i18n.HELP_TITLES["help.wiring"][i18n.get_lang()]:
                draw_connectors(inner).pack(fill="x", padx=4, pady=(6, 0))

            lines = body.strip("\n").splitlines()
            # width from the longest line for the same reason: nothing stretches it here,
            # and wrap="none" would otherwise clip the ends of the long ones.
            #
            # BOTH colours pinned, from the same palette as the drawing above it.  Pinning
            # the background and letting the foreground follow the system is exactly how
            # this panel once rendered as a blank rectangle in dark mode -- pin both or pin
            # neither.  And sharing the drawing's surface is what removes the seam: there is
            # no card sitting on a page any more, the drawing IS the page.
            txt = tk.Text(inner, wrap="none", padx=14, pady=10, borderwidth=0,
                        highlightthickness=0,
                        height=len(lines) + 2, width=max(len(l) for l in lines) + 2,
                        font=(MONO_FAMILY, 10),
                        bg=THEME["surface"], fg=THEME["ink"])
            txt.insert("1.0", "\n".join(lines))
            txt.configure(state="disabled")       # sized to its content: the tab scrolls,
            txt.pack(fill="x")                    # not the text box inside it

            def scroll(px, c=canvas):
                c.yview_scroll(px, "units")     # one unit == one pixel, set above

            # Every child, or the gesture dies wherever the pointer happens to be -- hovering
            # the connector drawing used to leave the page stuck.  Binding on the children
            # also has to swallow the event (the handlers return "break"), because Tk's own
            # Text bindings would otherwise scroll the text box inside the page instead of
            # the page, which is what let a tab drift above its own top.
            bind_scroll(canvas, scroll)
            bind_scroll(inner, scroll)

        nb.select(open_tab)
        return w        # returned so tools/check_gui_platform.py can inspect the real thing


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(prog="openm74-gui")
    parser.add_argument("--offline", nargs="?", const="", metavar="DIR",
                        help="file review only, optionally using records in DIR")
    args = parser.parse_args(argv)
    directory = os.path.abspath(args.offline) if args.offline else None
    if directory and not os.path.isdir(directory):
        parser.error("record directory does not exist: " + directory)
    # Remembered choice wins over detection, because a person who has picked a language has
    # said something more specific than their operating system did.
    i18n.set_lang(load_config().get("lang") or i18n.detect())
    root = tk.Tk()
    init_fonts()            # needs a root; picks each platform's own UI and fixed faces
    App(root, offline=args.offline is not None, record_dir=directory)
    root.mainloop()


if __name__ == "__main__":
    main()
