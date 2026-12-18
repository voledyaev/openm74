"""Review local evidence without starting a hardware operation."""

import hashlib
import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import job_record, job_report, read_record
from .i18n import t


def fingerprint(path):
    try:
        raw = job_record.read_regular(path, job_record.MAX_RECORD_BYTES)
    except (ValueError, OSError) as exc:
        raise job_record.RecordError("record_unreadable", str(exc)) from exc
    return path, hashlib.sha256(raw).hexdigest()


def checked_record(selection, image):
    if not selection:
        raise job_record.RecordError("record_required", "")
    path, _ = selection
    record = job_record.check_continuation(path, image)
    if fingerprint(path) != selection:
        raise job_record.RecordError("record_changed", "")
    return record


def _checked_file(item, code):
    try:
        data = job_record.read_regular(item["path"], job_record.IMAGE_BYTES)
        if len(data) == job_record.IMAGE_BYTES and job_record.digest(data) == item["sha256"]:
            return data
    except (OSError, ValueError, TypeError, KeyError):
        pass
    raise job_record.RecordError(code, "")


class RecordWindow(tk.Toplevel):
    def __init__(self, app, compare, *, writes_only=False):
        super().__init__(app.root)
        self.app = app
        self.writes_only = writes_only
        self.directory = app.record_dir or app.outdir
        self.compare = compare
        self.transient(app.root)
        self.title(t("record.choose" if writes_only else "record.title"))
        self.geometry("850x590")
        self.minsize(660, 390)
        self.bind("<Escape>", lambda _event: self.destroy())
        top = ttk.Frame(self, padding=10)
        top.pack(fill="x")
        ttk.Button(top, text=t("record.open"), command=self.pick).pack(side="right", padx=4)
        self.selector = ttk.Combobox(top, state="readonly")
        self.selector.pack(side="left", fill="x", expand=True)
        self.selector.bind("<<ComboboxSelected>>", lambda _event: self.show())
        actions = ttk.Frame(self, padding=10)
        actions.pack(side="bottom", fill="x")
        self.attach_btn = ttk.Button(actions, text=t("record.attach"), command=self.prepare)
        self.compare_btn = ttk.Button(actions, text=t("record.compare"), command=self.compare_files)
        self.export_btn = ttk.Button(actions, text=t("record.export"), command=self.export)
        for button in (self.attach_btn, self.compare_btn, self.export_btn):
            button.pack(side="left", padx=2)
        ttk.Button(actions, text=t("record.close"), command=self.destroy).pack(side="right")
        self.text = tk.Text(
            self, wrap="word", font="TkDefaultFont", padx=14, pady=10, spacing3=4, relief="flat"
        )
        bar = ttk.Scrollbar(self, command=self.text.yview)
        bar.pack(side="right", fill="y")
        self.text.configure(yscrollcommand=bar.set)
        self.text.pack(fill="both", expand=True)
        path = getattr(app.session, "record_path", None)
        if not writes_only and not path:
            path = getattr(app.session, "read_record_path", None)
        self.refresh(path)

    def load(self, path):
        if not self.writes_only and os.path.basename(path).startswith(read_record.PREFIX):
            return read_record.load_record(path)
        return job_record.load_record(path)

    def pick(self):
        patterns = ["openm74-job-*.json"]
        if not self.writes_only:
            patterns.append("openm74-read-*.json")
        path = filedialog.askopenfilename(
            parent=self, initialdir=self.directory, filetypes=[("OpenM74", tuple(patterns))]
        )
        if path:
            self.refresh(os.path.abspath(path))

    def refresh(self, path):
        try:
            rows = job_record.list_records(self.directory)
            if not self.writes_only:
                rows.extend(read_record.list_records(self.directory))
                rows.sort(
                    key=lambda pair: pair[1].get("updated", pair[1].get("created", "")),
                    reverse=True,
                )
        except job_record.RecordError as error:
            rows = []
            messagebox.showerror(t("record.title"), job_report.reason(error.code), parent=self)
        if path and not any(name == path for name, _ in rows):
            try:
                rows.insert(0, (path, self.load(path)))
            except job_record.RecordError as error:
                rows.insert(0, (path, dict(status="unreadable", error_code=error.code)))
        self.paths = [name for name, _ in rows]
        labels = []
        for name, row in rows:
            if row["status"] == "unreadable":
                labels.append(t("record.unreadable") + " · " + os.path.basename(name))
                continue
            reading = row["operation"] == "oneshot"
            image = row if reading else row["image"]
            when = row["created"] if reading else row["updated"]
            key = "record.unknown" if row["status"] == "running" else "record." + row["status"]
            status = job_report.read_status(row) if reading else t(key)
            labels.append(
                " · ".join(
                    (
                        t("record.read" if reading else "record.write"),
                        job_report.timestamp(when),
                        os.path.basename(image["path"]),
                        image["sha256"][:12],
                        status,
                        row["id"][:8],
                    )
                )
            )
        self.selector["values"] = labels
        if rows:
            self.selector.current(self.paths.index(path) if path in self.paths else 0)
        self.show()

    def show(self):
        self.record = self.selection = None
        text = t("record.empty_writes" if self.writes_only else "record.empty")
        if self.paths:
            path = self.paths[self.selector.current()]
            try:
                selection = fingerprint(path)
                record = self.load(path)
                text = job_report.render(record, local=True)
                self.selection, self.record = selection, record
            except job_record.RecordError as error:
                text = job_report.reason(error.code) + "\n" + path
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", text)
        self.text.configure(state="disabled")
        ready = self.record is not None
        self.reading = ready and self.record["operation"] == "oneshot"
        self.export_btn.state(["!disabled" if ready else "disabled"])
        if self.reading:
            self.attach_btn.configure(text=t("record.read_check"))
            self.attach_btn.state(["!disabled"])
            self.compare_btn.configure(
                text=t("record.ref_compare" if self.record["reference"] else "ui.hash_compare")
            )
            self.compare_btn.state(["!disabled"])
            return
        self.compare_btn.configure(text=t("record.compare"))
        self.review_only = self.app.offline or bool(ready and self.record.get("trial"))
        self.attach_btn.configure(text=t("record.check" if self.review_only else "record.attach"))
        self.compare_btn.state(
            ["!disabled" if ready and self.record.get("original_backup") else "disabled"]
        )
        eligible = ready and (self.review_only or self.record["status"] != "complete")
        self.attach_btn.state(["!disabled" if eligible else "disabled"])

    def current(self):
        if fingerprint(self.selection[0]) != self.selection:
            raise job_record.RecordError("record_changed", "")

    def prepare(self):
        if self.app.busy or self.app._closing:
            return
        try:
            self.current()
            if self.reading:
                read_record.verify_capture(self.record)
                text = job_report.read_status(self.record) + "\n" + t("record.capture_checked")
                if self.record["bytes"] < self.record["flash_bytes"]:
                    text += "\n" + t("record.not_full")
                messagebox.showinfo(t("record.read_check"), text, parent=self)
                return
            data = _checked_file(self.record["image"], "image_changed")
            if self.review_only:
                copy = self.record.get("original_backup")
                if not copy or not os.path.isfile(copy["path"]):
                    raise job_record.RecordError("backup_unavailable", "")
                _checked_file(copy, "backup_changed")
                text = t("record.checked")
                if self.record.get("trial"):
                    text += "\n" + t("record.trial_only")
                messagebox.showinfo(t("record.check"), text, parent=self)
                return
            checked_record(self.selection, data)
        except job_record.RecordError as error:
            messagebox.showerror(t("ui.blocking"), job_report.reason(error.code), parent=self)
            return
        self.app.select_record(self.selection, self.record["image"]["path"])
        self.destroy()

    def compare_files(self):
        try:
            self.current()
            if self.reading:
                read_record.verify_capture(self.record)
                ref = self.record["reference"]
                if ref:
                    read_record.verify_reference(self.record)
                self.compare(self, self.record["path"], ref["path"] if ref else "")
                return
            first, second = self.record["original_backup"], self.record["image"]
            _checked_file(first, "backup_changed")
            _checked_file(second, "image_changed")
        except job_record.RecordError as error:
            messagebox.showerror(t("ui.blocking"), job_report.reason(error.code), parent=self)
            return
        self.compare(self, first["path"], second["path"])

    def export(self):
        prefix = "openm74-trial-" if self.record.get("trial") else "openm74-"
        if self.reading:
            prefix = read_record.PREFIX
        path = filedialog.asksaveasfilename(
            parent=self,
            defaultextension=".txt",
            initialfile=prefix + self.record["id"] + ".txt",
            filetypes=[("UTF-8", "*.txt")],
        )
        if not path:
            return
        try:
            self.current()
            job_report.export(self.record, path)
        except (OSError, ValueError) as error:
            text = (
                job_report.reason(error.code)
                if isinstance(error, job_record.RecordError)
                else str(error)
            )
            messagebox.showerror(t("record.export_error"), text, parent=self)
            return
        messagebox.showinfo(t("record.export_ok"), path, parent=self)
