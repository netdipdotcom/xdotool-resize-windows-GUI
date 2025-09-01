#!/usr/bin/env python3
import subprocess
import sys
import os
import tkinter as tk
from tkinter import ttk, messagebox

# ---------- Helpers to call xdotool ----------

def which(cmd: str) -> bool:
    from shutil import which as _which
    return _which(cmd) is not None

def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)

def list_visible_window_ids() -> list[str]:
    # `xdotool search --onlyvisible --name .` returns IDs of visible windows
    cp = run(["xdotool", "search", "--onlyvisible", "--name", "."])
    if cp.returncode != 0:
        return []
    ids = [line.strip() for line in cp.stdout.splitlines() if line.strip().isdigit()]
    # reverse makes list roughly "newest on top"; feel free to remove if you prefer
    return list(reversed(ids))

def get_window_name(win_id: str) -> str:
    cp = run(["xdotool", "getwindowname", win_id])
    if cp.returncode != 0:
        return "(unknown)"
    return cp.stdout.rstrip("\n")

def get_window_pid(win_id: str) -> str:
    cp = run(["xdotool", "getwindowpid", win_id])
    if cp.returncode != 0:
        return ""
    return cp.stdout.strip()

def get_proc_name(pid: str) -> str:
    if not pid:
        return ""
    comm = f"/proc/{pid}/comm"
    try:
        with open(comm, "r") as f:
            return f.read().strip()
    except Exception:
        return ""

def get_geometry(win_id: str) -> dict:
    # `xdotool getwindowgeometry --shell` prints lines like: WIDTH=123\nHEIGHT=456\nX=...\nY=...
    cp = run(["xdotool", "getwindowgeometry", "--shell", win_id])
    if cp.returncode != 0:
        return {}
    geom = {}
    for line in cp.stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            geom[k.strip()] = v.strip()
    return geom

def resize_window(win_id: str, width: int, height: int) -> tuple[bool, str]:
    cp = run(["xdotool", "windowsize", win_id, str(width), str(height)])
    ok = (cp.returncode == 0)
    msg = cp.stderr.strip() if cp.stderr else ""
    return ok, msg

# ---------- GUI ----------

class XdotoolGUI(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("xdotool Window Resizer")
        self.minsize(720, 420)

        # Top: info + refresh
        topbar = ttk.Frame(self)
        topbar.pack(fill="x", padx=10, pady=(10, 6))
        self.env_label = ttk.Label(topbar, text=self._env_text(), foreground="#444")
        self.env_label.pack(side="left")
        ttk.Button(topbar, text="Refresh", command=self.refresh).pack(side="right")

        # Middle: tree of windows + details
        mid = ttk.Panedwindow(self, orient=tk.HORIZONTAL)
        mid.pack(fill="both", expand=True, padx=10, pady=6)

        # Left panel: window list
        left = ttk.Frame(mid)
        mid.add(left, weight=3)

        searchbar = ttk.Frame(left)
        searchbar.pack(fill="x", pady=(0, 6))
        ttk.Label(searchbar, text="Filter:").pack(side="left")
        self.filter_var = tk.StringVar()
        self.filter_var.trace_add("write", lambda *_: self.populate_tree())
        ttk.Entry(searchbar, textvariable=self.filter_var).pack(side="left", fill="x", expand=True, padx=(6,0))

        self.tree = ttk.Treeview(left, columns=("id","pid","proc","title"), show="headings", height=14)
        self.tree.heading("id", text="ID")
        self.tree.heading("pid", text="PID")
        self.tree.heading("proc", text="Process")
        self.tree.heading("title", text="Title")
        self.tree.column("id", width=110, anchor="w")
        self.tree.column("pid", width=80, anchor="w")
        self.tree.column("proc", width=140, anchor="w")
        self.tree.column("title", width=360, anchor="w")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)

        # Right panel: details + resize controls
        right = ttk.Frame(mid, padding=6)
        mid.add(right, weight=2)

        self.sel_label = ttk.Label(right, text="No window selected.", font=("", 11, "bold"))
        self.sel_label.pack(anchor="w", pady=(0,8))

        grid = ttk.Frame(right)
        grid.pack(anchor="w")

        ttk.Label(grid, text="Current Width:").grid(row=0, column=0, sticky="w")
        self.cur_w = ttk.Label(grid, text="-")
        self.cur_w.grid(row=0, column=1, sticky="w", padx=(8,0))

        ttk.Label(grid, text="Current Height:").grid(row=1, column=0, sticky="w")
        self.cur_h = ttk.Label(grid, text="-")
        self.cur_h.grid(row=1, column=1, sticky="w", padx=(8,0))

        ttk.Separator(right, orient="horizontal").pack(fill="x", pady=10)

        form = ttk.Frame(right)
        form.pack(anchor="w")

        ttk.Label(form, text="New Width:").grid(row=0, column=0, sticky="w")
        ttk.Label(form, text="New Height:").grid(row=1, column=0, sticky="w")

        self.width_var = tk.StringVar()
        self.height_var = tk.StringVar()

        w_entry = ttk.Entry(form, textvariable=self.width_var, width=12)
        h_entry = ttk.Entry(form, textvariable=self.height_var, width=12)
        w_entry.grid(row=0, column=1, sticky="w", padx=(8,0), pady=2)
        h_entry.grid(row=1, column=1, sticky="w", padx=(8,0), pady=2)

        btns = ttk.Frame(right)
        btns.pack(anchor="w", pady=10)
        self.resize_btn = ttk.Button(btns, text="Resize Window", command=self.do_resize, state="disabled")
        self.resize_btn.pack(side="left")

        self.status = ttk.Label(self, text="", foreground="#2a7")
        self.status.pack(fill="x", padx=10, pady=(0,10))

        # Data cache of windows
        self.windows = []  # list of dicts
        self.selected_id = None

        # Pre-flight checks and load
        self._initial_checks()
        self.refresh()

    def _env_text(self) -> str:
        disp = os.environ.get("DISPLAY", "(none)")
        session = os.environ.get("XDG_SESSION_TYPE", "(unknown)")
        return f"DISPLAY={disp} • Session={session} • Requires: xdotool (X11)"

    def _initial_checks(self):
        if not which("xdotool"):
            messagebox.showerror(
                "xdotool not found",
                "This app needs 'xdotool' in your PATH.\nInstall on Debian/Ubuntu:  sudo apt install xdotool"
            )
        # Warn if on Wayland (xdotool works best on X11)
        if os.environ.get("XDG_SESSION_TYPE","").lower() == "wayland":
            messagebox.showwarning(
                "Wayland session detected",
                "You're on Wayland. xdotool may not control windows reliably. "
                "Consider launching an X11 session or using XWayland-enabled apps."
            )

    def refresh(self):
        self.windows = self._collect_windows()
        self.populate_tree()
        self.status.config(text=f"Loaded {len(self.windows)} visible windows.")

    def _collect_windows(self) -> list[dict]:
        ids = list_visible_window_ids()
        out = []
        for wid in ids:
            title = get_window_name(wid)
            pid = get_window_pid(wid)
            proc = get_proc_name(pid)
            out.append({"id": wid, "pid": pid, "proc": proc, "title": title})
        return out

    def populate_tree(self):
        filt = self.filter_var.get().lower().strip()
        self.tree.delete(*self.tree.get_children())
        for w in self.windows:
            if filt:
                hay = f"{w['id']} {w['pid']} {w['proc']} {w['title']}".lower()
                if filt not in hay:
                    continue
            self.tree.insert("", "end", values=(w["id"], w["pid"], w["proc"], w["title"]))

    def on_select(self, _evt=None):
        sel = self.tree.selection()
        if not sel:
            self.selected_id = None
            self.sel_label.config(text="No window selected.")
            self.cur_w.config(text="-")
            self.cur_h.config(text="-")
            self.resize_btn.config(state="disabled")
            return
        item = self.tree.item(sel[0])
        wid = str(item["values"][0])
        self.selected_id = wid

        # Update header and geometry
        title = str(item["values"][3])
        self.sel_label.config(text=f"Selected: {title} (ID {wid})")

        geom = get_geometry(wid)
        w = geom.get("WIDTH", "-")
        h = geom.get("HEIGHT", "-")
        self.cur_w.config(text=w)
        self.cur_h.config(text=h)

        # Prefill entries with current values
        if w.isdigit():
            self.width_var.set(w)
        if h.isdigit():
            self.height_var.set(h)

        self.resize_btn.config(state="normal")

    def do_resize(self):
        if not self.selected_id:
            messagebox.showinfo("No Selection", "Pick a window from the list first.")
            return
        try:
            w = int(self.width_var.get())
            h = int(self.height_var.get())
            if w <= 0 or h <= 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid dimensions", "Width and Height must be positive integers.")
            return

        ok, err = resize_window(self.selected_id, w, h)
        if ok:
            self.status.config(text=f"Resized window {self.selected_id} to {w}x{h}.")
            # Refresh displayed geometry
            geom = get_geometry(self.selected_id)
            self.cur_w.config(text=geom.get("WIDTH","-"))
            self.cur_h.config(text=geom.get("HEIGHT","-"))
        else:
            messagebox.showerror("Resize failed", err or "Unknown error from xdotool.")

def main():
    # Basic guard for headless usage
    if not which("xdotool"):
        print("Error: 'xdotool' not found in PATH. Install it (e.g., 'sudo apt install xdotool').", file=sys.stderr)
        sys.exit(1)
    app = XdotoolGUI()
    app.mainloop()

if __name__ == "__main__":
    main()
