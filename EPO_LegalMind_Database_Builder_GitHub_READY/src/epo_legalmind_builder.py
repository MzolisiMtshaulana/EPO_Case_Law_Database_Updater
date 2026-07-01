from __future__ import annotations

import argparse
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from epo_parser_core import ExportOptions, export_decisions

APP_TITLE = "EPO LegalMind Database Builder"

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("820x560")
        self.resizable(True, True)
        self.msg_queue: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None
        self._build_ui()
        self.after(200, self._poll_queue)

    def _build_ui(self):
        pad = {"padx": 10, "pady": 6}
        frm = ttk.Frame(self)
        frm.pack(fill="both", expand=True, padx=12, pady=12)

        ttk.Label(frm, text="Source EPO XML or ZIP:").grid(row=0, column=0, sticky="w", **pad)
        self.input_var = tk.StringVar()
        ttk.Entry(frm, textvariable=self.input_var).grid(row=0, column=1, sticky="ew", **pad)
        ttk.Button(frm, text="Browse...", command=self.browse_input).grid(row=0, column=2, **pad)

        ttk.Label(frm, text="Output database folder:").grid(row=1, column=0, sticky="w", **pad)
        self.output_var = tk.StringVar()
        ttk.Entry(frm, textvariable=self.output_var).grid(row=1, column=1, sticky="ew", **pad)
        ttk.Button(frm, text="Browse...", command=self.browse_output).grid(row=1, column=2, **pad)

        ttk.Label(frm, text="Language mode:").grid(row=2, column=0, sticky="w", **pad)
        self.lang_var = tk.StringVar(value="all")
        lang_combo = ttk.Combobox(frm, textvariable=self.lang_var, state="readonly", values=["all", "procedure", "en", "first-per-ecli"])
        lang_combo.grid(row=2, column=1, sticky="w", **pad)

        options = ttk.LabelFrame(frm, text="Options")
        options.grid(row=3, column=0, columnspan=3, sticky="ew", padx=10, pady=8)
        self.incremental_var = tk.BooleanVar(value=True)
        self.update_changed_var = tk.BooleanVar(value=True)
        self.limit_var = tk.StringVar(value="")
        ttk.Checkbutton(options, text="Incremental update: skip cases already present", variable=self.incremental_var).grid(row=0, column=0, sticky="w", padx=10, pady=6)
        ttk.Checkbutton(options, text="Replace changed/corrected decisions", variable=self.update_changed_var).grid(row=1, column=0, sticky="w", padx=10, pady=6)
        ttk.Label(options, text="Test limit (optional):").grid(row=0, column=1, sticky="e", padx=10, pady=6)
        ttk.Entry(options, textvariable=self.limit_var, width=10).grid(row=0, column=2, sticky="w", padx=10, pady=6)

        self.start_button = ttk.Button(frm, text="Build / Update Database", command=self.start)
        self.start_button.grid(row=4, column=0, sticky="w", **pad)
        ttk.Button(frm, text="Open Output Folder", command=self.open_output).grid(row=4, column=1, sticky="w", **pad)

        self.progress = ttk.Progressbar(frm, mode="indeterminate")
        self.progress.grid(row=5, column=0, columnspan=3, sticky="ew", padx=10, pady=6)

        self.status_var = tk.StringVar(value="Ready.")
        ttk.Label(frm, textvariable=self.status_var).grid(row=6, column=0, columnspan=3, sticky="w", padx=10, pady=4)

        log_frame = ttk.LabelFrame(frm, text="Log")
        log_frame.grid(row=7, column=0, columnspan=3, sticky="nsew", padx=10, pady=8)
        self.log_text = tk.Text(log_frame, height=15, wrap="word")
        self.log_text.pack(side="left", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        scrollbar.pack(side="right", fill="y")
        self.log_text.configure(yscrollcommand=scrollbar.set)

        frm.columnconfigure(1, weight=1)
        frm.rowconfigure(7, weight=1)

    def browse_input(self):
        p = filedialog.askopenfilename(filetypes=[("XML/ZIP files", "*.xml *.zip"), ("All files", "*.*")])
        if p:
            self.input_var.set(p)

    def browse_output(self):
        p = filedialog.askdirectory()
        if p:
            self.output_var.set(p)

    def log(self, msg: str):
        self.log_text.insert("end", msg + "\n")
        self.log_text.see("end")

    def start(self):
        if self.worker and self.worker.is_alive():
            messagebox.showinfo(APP_TITLE, "An import is already running.")
            return
        input_path = Path(self.input_var.get().strip())
        output_dir = Path(self.output_var.get().strip())
        if not input_path.exists():
            messagebox.showerror(APP_TITLE, "Please select a valid XML or ZIP file.")
            return
        if not str(output_dir):
            messagebox.showerror(APP_TITLE, "Please select an output folder.")
            return
        try:
            limit = int(self.limit_var.get()) if self.limit_var.get().strip() else None
        except ValueError:
            messagebox.showerror(APP_TITLE, "Test limit must be a number.")
            return
        opts = ExportOptions(
            input_path=input_path,
            output_dir=output_dir,
            language_mode=self.lang_var.get(),
            rebuild=not self.incremental_var.get(),
            update_changed=self.update_changed_var.get(),
            limit=limit,
        )
        self.start_button.configure(state="disabled")
        self.progress.start(10)
        self.log("Starting import...")
        self.worker = threading.Thread(target=self._run_worker, args=(opts,), daemon=True)
        self.worker.start()

    def _run_worker(self, opts: ExportOptions):
        def progress(msg, stats):
            self.msg_queue.put(("progress", msg, stats))
        try:
            stats = export_decisions(opts, progress=progress)
            self.msg_queue.put(("done", stats))
        except Exception as exc:
            self.msg_queue.put(("error", str(exc)))

    def _poll_queue(self):
        try:
            while True:
                item = self.msg_queue.get_nowait()
                kind = item[0]
                if kind == "progress":
                    _, msg, stats = item
                    self.status_var.set(msg)
                    self.log(msg)
                elif kind == "done":
                    _, stats = item
                    self.progress.stop()
                    self.start_button.configure(state="normal")
                    msg = f"Finished. New: {stats.written_new:,}; updated: {stats.updated_changed:,}; skipped: {stats.skipped_existing:,}; errors: {stats.errors:,}."
                    self.status_var.set(msg)
                    self.log(msg)
                    messagebox.showinfo(APP_TITLE, msg)
                elif kind == "error":
                    _, err = item
                    self.progress.stop()
                    self.start_button.configure(state="normal")
                    self.status_var.set("Error.")
                    self.log("ERROR: " + err)
                    messagebox.showerror(APP_TITLE, err)
        except queue.Empty:
            pass
        self.after(200, self._poll_queue)

    def open_output(self):
        p = self.output_var.get().strip()
        if p:
            import os
            os.startfile(p)


def cli_main():
    parser = argparse.ArgumentParser(description="Build/update an EPO LegalMind database from EPO XML/ZIP.")
    parser.add_argument("input", nargs="?", help="EPO XML or ZIP")
    parser.add_argument("output", nargs="?", help="Output database folder")
    parser.add_argument("--language-mode", choices=["all", "procedure", "en", "first-per-ecli"], default="all")
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--no-update-changed", action="store_true")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.input and args.output:
        opts = ExportOptions(Path(args.input), Path(args.output), args.language_mode, args.rebuild, not args.no_update_changed, args.limit)
        export_decisions(opts, progress=lambda msg, stats: print(msg))
    else:
        App().mainloop()

if __name__ == "__main__":
    cli_main()
