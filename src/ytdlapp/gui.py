"""Desktop app (tkinter, no extra dependencies).

The window never talks to yt-dlp directly: it submits links to the Engine and renders whatever the
Store says every few hundred milliseconds. That keeps the UI responsive for playlists of thousands."""

from __future__ import annotations

import os
import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from . import APP_NAME, __version__, config, runtime, urls
from .backend import BackendConfig, YtDlpBackend
from .disclaimer import FULL_TERMS, SHORT_NOTICE
from .engine import Engine, EngineConfig
from .models import AUDIO_FORMATS, QUALITIES, Options, Status
from .progress import KIND_LABEL, STATUS_LABEL, fmt_bytes, fmt_duration, fmt_speed, summarize
from .store import QueueLocked, Store

POLL_MS = 400
COLUMNS = (
    ("n", "#", 46, "e", False),
    ("playlist", "Playlist", 130, "w", False),
    ("title", "Title / link", 300, "w", True),
    ("type", "Type", 60, "w", False),
    ("status", "Status", 105, "w", False),
    ("progress", "Progress", 70, "e", False),
    ("speed", "Speed", 85, "e", False),
    ("eta", "ETA", 60, "e", False),
    ("details", "Details", 260, "w", True),
)


def open_folder(path: str | os.PathLike) -> None:
    p = str(path)
    Path(p).mkdir(parents=True, exist_ok=True)
    try:
        if sys.platform == "win32":
            os.startfile(p)  # type: ignore[attr-defined]  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", p])
        else:
            subprocess.Popen(["xdg-open", p])
    except OSError as exc:
        messagebox.showerror(APP_NAME, f"Could not open the folder:\n{exc}")


class App:
    def __init__(self, root: tk.Tk, store: Store, engine: Engine, ask_terms: bool = True):
        self.root, self.store, self.engine = root, store, engine
        self._rows: dict[str, tuple[int, int]] = {}  # task id -> (rev, row index)
        self._last_version = -1
        self._closing = False

        root.title(f"{APP_NAME} {__version__}")
        root.geometry("1100x780")
        root.minsize(900, 620)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.mode = tk.StringVar(value="video")
        self.quality = tk.StringVar(value="best")
        self.audio_format = tk.StringVar(value="mp3")
        self.out_dir = tk.StringVar(value=str(config.default_download_dir()))
        self.pl_start = tk.StringVar()
        self.pl_end = tk.StringVar()
        self.workers = tk.IntVar(value=engine.config.workers)
        self.subfolders = tk.BooleanVar(value=True)
        self.noplaylist = tk.BooleanVar(value=False)
        self.show_log = tk.BooleanVar(value=False)

        self._build_menu()
        self._build_ui()
        self._tick()
        if ask_terms:
            root.after(200, self._ensure_terms)
        pending = store.queued_count()
        if pending:
            engine.pause()
            self._flash(f"{pending} unfinished item(s) from your last session are waiting. Click Resume to continue.")

    # ------------------------------------------------------------------ construction
    def _build_menu(self) -> None:
        bar = tk.Menu(self.root)
        f = tk.Menu(bar, tearoff=False)
        f.add_command(label="Load links from file...", command=self.load_file)
        f.add_command(label="Open download folder", command=lambda: open_folder(self.out_dir.get()))
        f.add_separator()
        f.add_command(label="Quit", command=self.on_close)
        bar.add_cascade(label="File", menu=f)
        q = tk.Menu(bar, tearoff=False)
        q.add_command(label="Retry failed items", command=self.retry_failed)
        q.add_command(label="Cancel everything", command=self.cancel_all)
        q.add_command(label="Clear finished items from list", command=self.clear_finished)
        bar.add_cascade(label="Queue", menu=q)
        h = tk.Menu(bar, tearoff=False)
        h.add_command(label="Terms & responsible use", command=self.show_terms)
        h.add_command(label="Environment check", command=self.show_doctor)
        bar.add_cascade(label="Help", menu=h)
        self.root.config(menu=bar)

    def _build_ui(self) -> None:
        pad = {"padx": 10, "pady": 4}
        outer = ttk.Frame(self.root, padding=6)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(3, weight=1)

        # notice
        ttk.Label(outer, text=SHORT_NOTICE, wraplength=1040, foreground="#92400e", justify="left").grid(
            row=0, column=0, sticky="we", **pad
        )

        # 1. links + options
        box = ttk.LabelFrame(outer, text="1. Links: any number of videos and playlists, one per line", padding=8)
        box.grid(row=1, column=0, sticky="we", **pad)
        box.columnconfigure(0, weight=1)
        self.links = tk.Text(box, height=4, wrap="none", undo=True)
        self.links.grid(row=0, column=0, rowspan=3, sticky="we")
        self.links.bind("<<Modified>>", self._on_links_changed)
        sb = ttk.Scrollbar(box, command=self.links.yview)
        sb.grid(row=0, column=1, rowspan=3, sticky="ns")
        self.links.config(yscrollcommand=sb.set)
        ttk.Button(box, text="Paste", command=self.paste).grid(row=0, column=2, sticky="we", padx=(8, 0))
        ttk.Button(box, text="Load file...", command=self.load_file).grid(row=1, column=2, sticky="we", padx=(8, 0))
        ttk.Button(box, text="Clear", command=lambda: self.links.delete("1.0", "end")).grid(
            row=2, column=2, sticky="we", padx=(8, 0)
        )
        self.link_info = ttk.Label(box, text="", foreground="#555")
        self.link_info.grid(row=3, column=0, columnspan=3, sticky="w", pady=(4, 0))

        opt = ttk.Frame(box)
        opt.grid(row=4, column=0, columnspan=3, sticky="we", pady=(6, 0))
        r = 0
        ttk.Label(opt, text="Download:").grid(row=r, column=0, sticky="w")
        for i, (label, val) in enumerate((("Video (MP4)", "video"), ("Audio only", "audio"), ("Both", "both"))):
            ttk.Radiobutton(opt, text=label, value=val, variable=self.mode).grid(row=r, column=1 + i, sticky="w", padx=4)
        ttk.Label(opt, text="Max quality:").grid(row=r, column=4, sticky="e", padx=(16, 4))
        ttk.Combobox(opt, textvariable=self.quality, values=QUALITIES, width=7, state="readonly").grid(row=r, column=5)
        ttk.Label(opt, text="Audio format:").grid(row=r, column=6, sticky="e", padx=(16, 4))
        ttk.Combobox(opt, textvariable=self.audio_format, values=AUDIO_FORMATS, width=6, state="readonly").grid(
            row=r, column=7
        )
        r = 1
        ttk.Label(opt, text="Save to:").grid(row=r, column=0, sticky="w", pady=(6, 0))
        ttk.Entry(opt, textvariable=self.out_dir).grid(row=r, column=1, columnspan=5, sticky="we", pady=(6, 0), padx=4)
        ttk.Button(opt, text="Browse...", command=self.browse).grid(row=r, column=6, columnspan=2, sticky="w", pady=(6, 0))
        opt.columnconfigure(5, weight=1)
        r = 2
        ttk.Label(opt, text="Playlist items:").grid(row=r, column=0, sticky="w", pady=(6, 0))
        pl = ttk.Frame(opt)
        pl.grid(row=r, column=1, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Entry(pl, textvariable=self.pl_start, width=5).pack(side="left", padx=4)
        ttk.Label(pl, text="to").pack(side="left")
        ttk.Entry(pl, textvariable=self.pl_end, width=5).pack(side="left", padx=4)
        ttk.Label(pl, text="(empty = all)", foreground="#555").pack(side="left")
        ttk.Label(opt, text="Parallel downloads:").grid(row=r, column=4, columnspan=2, sticky="e", pady=(6, 0))
        ttk.Spinbox(opt, from_=1, to=4, width=3, textvariable=self.workers, command=self._workers_changed).grid(
            row=r, column=6, sticky="w", pady=(6, 0), padx=4
        )
        r = 3
        ttk.Checkbutton(opt, text="Put each playlist in its own folder", variable=self.subfolders).grid(
            row=r, column=0, columnspan=4, sticky="w", pady=(4, 0)
        )
        ttk.Checkbutton(
            opt, text="Link inside a playlist: download only that video", variable=self.noplaylist
        ).grid(row=r, column=4, columnspan=4, sticky="w", pady=(4, 0))

        # action bar
        bar = ttk.Frame(outer)
        bar.grid(row=2, column=0, sticky="we", **pad)
        self.add_btn = ttk.Button(bar, text="Add to queue & start", command=self.add_from_text)
        self.add_btn.pack(side="left")
        self.pause_btn = ttk.Button(bar, text="Pause", command=self.toggle_pause)
        self.pause_btn.pack(side="left", padx=(12, 0))
        ttk.Button(bar, text="Cancel all", command=self.cancel_all).pack(side="left", padx=4)
        self.retry_btn = ttk.Button(bar, text="Retry failed", command=self.retry_failed)
        self.retry_btn.pack(side="left", padx=4)
        ttk.Button(bar, text="Clear finished", command=self.clear_finished).pack(side="left", padx=4)
        ttk.Button(bar, text="Open folder", command=lambda: open_folder(self.out_dir.get())).pack(side="right")

        # 2. progress + table
        prog = ttk.LabelFrame(outer, text="2. Progress", padding=8)
        prog.grid(row=3, column=0, sticky="nsew", **pad)
        prog.columnconfigure(0, weight=1)
        prog.rowconfigure(4, weight=1)
        self.headline = ttk.Label(prog, text="Nothing queued", font=("TkDefaultFont", 11, "bold"))
        self.headline.grid(row=0, column=0, sticky="w")
        self.overall = ttk.Progressbar(prog, maximum=100, mode="determinate")
        self.overall.grid(row=1, column=0, sticky="we", pady=4)
        self.meta = ttk.Label(prog, text="", foreground="#555")
        self.meta.grid(row=2, column=0, sticky="w")
        self.banner = tk.Label(prog, text="", bg="#fef3c7", fg="#92400e", anchor="w", padx=8, pady=4)
        self.banner.grid(row=3, column=0, sticky="we", pady=(4, 4))
        self.banner.grid_remove()

        tf = ttk.Frame(prog)
        tf.grid(row=4, column=0, sticky="nsew")
        tf.columnconfigure(0, weight=1)
        tf.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(tf, columns=[c[0] for c in COLUMNS], show="headings", selectmode="extended")
        for key, title, width, anchor, stretch in COLUMNS:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, anchor=anchor, stretch=stretch, minwidth=40)
        ysb = ttk.Scrollbar(tf, orient="vertical", command=self.tree.yview)
        xsb = ttk.Scrollbar(tf, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        ysb.grid(row=0, column=1, sticky="ns")
        xsb.grid(row=1, column=0, sticky="we")
        self.tree.tag_configure(Status.DONE, foreground="#15803d")
        self.tree.tag_configure(Status.FAILED, foreground="#b91c1c")
        self.tree.tag_configure(Status.RETRYING, foreground="#b45309")
        self.tree.tag_configure(Status.CANCELLED, foreground="#6b7280")
        self.tree.tag_configure(Status.SKIPPED, foreground="#6b7280")
        self.tree.bind("<Double-1>", lambda e: self.show_details())
        self.tree.bind("<Button-3>", self._popup)
        self.tree.bind("<Button-2>", self._popup)
        self.tree.bind("<Control-Button-1>", self._popup)
        self.menu = tk.Menu(self.root, tearoff=False)
        self.menu.add_command(label="Details...", command=self.show_details)
        self.menu.add_command(label="Retry", command=lambda: self._selected_action("retry"))
        self.menu.add_command(label="Cancel", command=lambda: self._selected_action("cancel"))
        self.menu.add_command(label="Remove from list", command=lambda: self._selected_action("remove"))
        self.menu.add_command(label="Copy link", command=self.copy_link)

        ttk.Checkbutton(prog, text="Show activity log", variable=self.show_log, command=self._toggle_log).grid(
            row=5, column=0, sticky="w", pady=(6, 0)
        )
        self.log_box = scrolledtext.ScrolledText(prog, height=7, state="disabled", font=("TkFixedFont", 9))
        self.log_box.grid(row=6, column=0, sticky="we")
        self.log_box.grid_remove()
        self._log_seq = 0

        self.status = ttk.Label(outer, text="", foreground="#555")
        self.status.grid(row=4, column=0, sticky="we", padx=10)

    # ------------------------------------------------------------------ input handling
    def _on_links_changed(self, _e=None) -> None:
        if not self.links.edit_modified():
            return
        self.links.edit_modified(False)
        found = urls.extract_urls(self.links.get("1.0", "end"))
        if not found:
            self.link_info.config(text="")
            return
        n_pl = sum(1 for u in found if urls.classify(u, self.noplaylist.get()) != urls.VIDEO)
        self.link_info.config(text=f"{len(found)} link(s) detected: {len(found) - n_pl} video(s), {n_pl} playlist/channel link(s)")

    def paste(self) -> None:
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            self._flash("Clipboard is empty.")
            return
        cur = self.links.get("1.0", "end").strip()
        if cur:
            self.links.insert("end", "\n")
        self.links.insert("end", text.strip() + "\n")

    def load_file(self) -> None:
        path = filedialog.askopenfilename(title="Choose a text file with links", filetypes=[("Text files", "*.txt"), ("All files", "*.*")])
        if not path:
            return
        try:
            found = urls.read_links_file(path)
        except OSError as exc:
            messagebox.showerror(APP_NAME, f"Cannot read file:\n{exc}")
            return
        if self.links.get("1.0", "end").strip():
            self.links.insert("end", "\n")
        self.links.insert("end", "\n".join(found) + "\n")
        self._flash(f"Loaded {len(found)} link(s) from {Path(path).name}")

    def browse(self) -> None:
        d = filedialog.askdirectory(initialdir=self.out_dir.get() or str(Path.home()))
        if d:
            self.out_dir.set(d)

    def _int_or_none(self, var: tk.StringVar) -> int | None:
        text = var.get().strip()
        return int(text) if text.isdigit() and int(text) > 0 else None

    def build_options(self) -> Options:
        return Options(
            mode=self.mode.get(),
            quality=self.quality.get(),
            audio_format=self.audio_format.get(),
            out_dir=str(Path(self.out_dir.get().strip() or config.default_download_dir()).expanduser()),
            playlist_subfolders=self.subfolders.get(),
            noplaylist=self.noplaylist.get(),
            playlist_start=self._int_or_none(self.pl_start),
            playlist_end=self._int_or_none(self.pl_end),
        )

    def add_links(self, links: list[str]) -> None:
        opts = self.build_options()
        try:
            Path(opts.out_dir).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror(APP_NAME, f"Cannot use that download folder:\n{exc}")
            return
        res = self.engine.submit(links, opts)
        bits = [f"{res.added} item(s) added"]
        if res.duplicates:
            bits.append(f"{res.duplicates} already queued or downloaded")
        if res.invalid:
            bits.append(f"{len(res.invalid)} unsupported link(s) ignored")
        self._flash(" - ".join(bits))
        if self.engine.paused:
            self.engine.resume()

    def add_from_text(self) -> None:
        links = urls.extract_urls(self.links.get("1.0", "end"))
        if not links:
            messagebox.showinfo(APP_NAME, "Paste or load at least one video or playlist link first.")
            return
        self.add_links(links)
        self.links.delete("1.0", "end")

    # ------------------------------------------------------------------ queue actions
    def toggle_pause(self) -> None:
        self.engine.resume() if self.engine.paused else self.engine.pause()
        self.refresh()

    def cancel_all(self) -> None:
        if self.store.active_count() and messagebox.askyesno(APP_NAME, "Cancel all waiting and running items?"):
            self.engine.cancel_all()
            self.refresh()

    def retry_failed(self) -> None:
        n = self.engine.retry_failed()
        if self.engine.paused:
            self.engine.resume()
        self._flash(f"{n} item(s) queued again" if n else "No failed items to retry")
        self.refresh()

    def clear_finished(self) -> None:
        self.store.remove()
        self.refresh()

    def _selected(self) -> list[str]:
        return list(self.tree.selection())

    def _selected_action(self, action: str) -> None:
        ids = self._selected()
        if not ids:
            return
        if action == "retry":
            self.engine.retry_failed(ids)
        elif action == "cancel":
            for i in ids:
                self.engine.cancel(i)
        elif action == "remove":
            self.store.remove(ids)
        self.refresh()

    def _popup(self, event) -> None:
        row = self.tree.identify_row(event.y)
        if row:
            if row not in self.tree.selection():
                self.tree.selection_set(row)
            self.menu.tk_popup(event.x_root, event.y_root)

    def copy_link(self) -> None:
        ids = self._selected()
        if ids and (t := self.store.get(ids[0])):
            self.root.clipboard_clear()
            self.root.clipboard_append(t.url)

    def show_details(self) -> None:
        ids = self._selected()
        if not ids or not (t := self.store.get(ids[0])):
            return
        lines = [
            f"Title:     {t.label}",
            f"Type:      {KIND_LABEL.get(t.kind, t.kind)}",
            f"Status:    {STATUS_LABEL.get(t.status, t.status)}  (attempts: {t.attempts})",
            f"Link:      {t.url}",
        ]
        if t.playlist_title:
            lines.append(f"Playlist:  {t.playlist_title} (#{t.playlist_index} of {t.playlist_count})")
        if t.filepath:
            lines.append(f"File:      {t.filepath}")
        if t.error:
            lines += ["", f"Error:     {t.error}"]
        if t.hint:
            lines.append(f"What to do: {t.hint}")
        self._text_dialog("Item details", "\n".join(lines), 760, 300)

    def _text_dialog(self, title: str, text: str, w: int = 760, h: int = 520) -> None:
        win = tk.Toplevel(self.root)
        win.title(title)
        win.geometry(f"{w}x{h}")
        box = scrolledtext.ScrolledText(win, wrap="word")
        box.insert("1.0", text)
        box.config(state="disabled")
        box.pack(fill="both", expand=True, padx=8, pady=8)
        ttk.Button(win, text="Close", command=win.destroy).pack(pady=(0, 8))
        win.transient(self.root)

    def show_terms(self) -> None:
        self._text_dialog("Terms of responsible use", FULL_TERMS)

    def show_doctor(self) -> None:
        rows = [f"[{'OK' if ok else '!!'}] {name}: {detail}" for name, ok, detail in runtime.diagnostics()]
        rows += ["", f"Data folder: {config.data_dir()}", f"Version: {__version__}"]
        self._text_dialog("Environment check", "\n".join(rows), 760, 300)

    def _workers_changed(self) -> None:
        try:
            self.engine.set_workers(int(self.workers.get()))
        except (tk.TclError, ValueError):
            pass

    def _toggle_log(self) -> None:
        (self.log_box.grid if self.show_log.get() else self.log_box.grid_remove)()

    def _flash(self, text: str) -> None:
        self.status.config(text=text)

    # ------------------------------------------------------------------ terms
    def _ensure_terms(self) -> None:
        if config.terms_accepted():
            return
        win = tk.Toplevel(self.root)
        win.title("Terms of responsible use")
        win.geometry("720x560")
        win.transient(self.root)
        win.grab_set()
        box = scrolledtext.ScrolledText(win, wrap="word")
        box.insert("1.0", FULL_TERMS)
        box.config(state="disabled")
        box.pack(fill="both", expand=True, padx=8, pady=8)
        agree = tk.BooleanVar()
        btn = ttk.Button(win, text="Continue", state="disabled")
        ttk.Checkbutton(
            win,
            text="I have read these terms. I will only download content I am allowed to download.",
            variable=agree,
            command=lambda: btn.config(state="normal" if agree.get() else "disabled"),
        ).pack(anchor="w", padx=10)

        def accept() -> None:
            config.accept_terms()
            win.destroy()

        btn.config(command=accept)
        btn.pack(side="right", padx=10, pady=8)
        ttk.Button(win, text="Quit", command=self.on_close).pack(side="right", pady=8)
        win.protocol("WM_DELETE_WINDOW", self.on_close)

    # ------------------------------------------------------------------ periodic refresh
    @staticmethod
    def _row_values(t, n: int) -> tuple:
        running = t.status in (Status.RUNNING, Status.RETRYING)
        status = (t.phase or "Downloading") if t.status == Status.RUNNING else STATUS_LABEL.get(t.status, t.status)
        if t.status in (Status.RUNNING, Status.RETRYING, Status.DONE):
            progress = f"{(100 if t.status == Status.DONE else t.percent):.0f}%"
        else:
            progress = ""
        if t.status == Status.FAILED:
            details = t.error
        elif t.status == Status.DONE:
            details = f"{fmt_bytes(t.filesize)}  {Path(t.filepath).name}" if t.filepath else ""
        else:
            details = t.note
        title = t.label
        if t.playlist_index:
            title = f"{t.playlist_index:02d}. {title}"
        return (
            n,
            t.playlist_title,
            title,
            KIND_LABEL.get(t.kind, t.kind),
            status,
            progress,
            fmt_speed(t.speed) if t.status == Status.RUNNING and t.speed else "",
            fmt_duration(t.eta) if running and t.eta is not None and t.status == Status.RUNNING else "",
            details,
        )

    def _tick(self) -> None:
        if self._closing:
            return
        try:
            self.refresh()
        finally:
            self.root.after(POLL_MS, self._tick)

    def refresh(self) -> None:
        version, tasks, meta = self.store.snapshot()
        cooldown = max(0.0, (meta.get("cooldown_until") or 0.0) - time.time())
        if version == self._last_version and not cooldown:
            return
        self._last_version = version
        s = summarize(tasks, self.engine.config.workers)
        self.headline.config(text=s.headline)
        self.overall["value"] = s.percent
        bits = [f"{s.percent:.0f}% overall"]
        if s.speed:
            bits.append(fmt_speed(s.speed))
        if s.eta_seconds is not None:
            bits.append(f"ETA {fmt_duration(s.eta_seconds)}")
        self.meta.config(text="  |  ".join(bits))

        if cooldown >= 1:
            self.banner.config(text=f"  The server asked us to slow down (HTTP 429/503). Resuming automatically in {int(cooldown)}s. No action needed.")
            self.banner.grid()
        elif self.engine.paused:
            self.banner.config(text="  Paused: running items finish, nothing new starts. Click Resume to continue.")
            self.banner.grid()
        else:
            self.banner.grid_remove()

        self.pause_btn.config(text="Resume" if self.engine.paused else "Pause")
        failed = s.failed + s.cancelled
        self.retry_btn.config(text=f"Retry failed ({failed})" if failed else "Retry failed", state="normal" if failed else "disabled")
        self._sync_table(tasks)
        self._sync_log()

    def _sync_table(self, tasks) -> None:
        keep = {t.id for t in tasks}
        for gone in set(self._rows) - keep:
            self.tree.delete(gone)
            del self._rows[gone]
        for i, t in enumerate(tasks):
            vals = self._row_values(t, i + 1)
            known = self._rows.get(t.id)
            if known is None:
                self.tree.insert("", i, iid=t.id, values=vals, tags=(t.status,))
            else:
                old_rev, old_i = known
                if t.rev != old_rev or i != old_i:
                    self.tree.item(t.id, values=vals, tags=(t.status,))
                if i != old_i:
                    self.tree.move(t.id, "", i)
            self._rows[t.id] = (t.rev, i)

    def _sync_log(self) -> None:
        new = self.store.logs_since(self._log_seq)
        if not new:
            return
        self._log_seq = new[-1]["seq"]
        self.log_box.config(state="normal")
        for entry in new:
            stamp = time.strftime("%H:%M:%S", time.localtime(entry["time"]))
            self.log_box.insert("end", f"{stamp} {entry['level'].upper():<7} {entry['message']}\n")
        self.log_box.see("end")
        self.log_box.config(state="disabled")

    # ------------------------------------------------------------------ shutdown
    def on_close(self) -> None:
        if self._closing:
            return
        if self.store.active_count() and not messagebox.askyesno(
            APP_NAME, "Downloads are still in progress.\n\nStop and exit? Unfinished items are saved and can be resumed next time."
        ):
            return
        self._closing = True
        self.root.title(f"{APP_NAME}: saving...")
        self.root.update_idletasks()
        self.engine.shutdown(wait=True, timeout=10)
        self.store.close()
        self.root.destroy()


def main() -> None:
    if sys.stdout is None:  # windowed executables have no console
        sys.stdout = sys.stderr = open(os.devnull, "w")  # noqa: SIM115
    try:  # crisp text on high-DPI Windows displays
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    root = tk.Tk()
    try:
        store = Store(config.queue_path("gui"))
    except QueueLocked as exc:
        messagebox.showerror(APP_NAME, str(exc))
        root.destroy()
        return
    backend = YtDlpBackend(BackendConfig(), log_sink=lambda level, msg: store.log(msg, level))
    engine = Engine(store, backend, EngineConfig(workers=2, keep_alive=True))
    engine.start()
    App(root, store, engine)
    root.mainloop()


if __name__ == "__main__":
    main()
