"""Local, file-by-file change review for Agent Reliability Workbench."""

import difflib
import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import tkinter as tk
from tkinter import messagebox, ttk


ROOT = Path(__file__).resolve().parents[1]
STORE = Path(os.environ["LOCALAPPDATA"]) / "AgentReliabilityWorkbench" / "Review"
STORE.mkdir(parents=True, exist_ok=True)
project = hashlib.sha256(str(ROOT).encode()).hexdigest()[:16]
db = sqlite3.connect(STORE / f"{project}.sqlite3")
db.execute("""CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY, revision TEXT, path TEXT, action TEXT,
    before BLOB, after BLOB, saved_at TEXT DEFAULT CURRENT_TIMESTAMP
)""")


def git(*args):
    return subprocess.check_output(
        ["git", *args], cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW
    )


def target(name):
    path = ROOT / name
    if path.resolve() != path or not path.is_relative_to(ROOT):
        raise ValueError("Only regular project files can be reviewed.")
    return path


def read(path):
    return path.read_bytes() if path.exists() else None


def lines(data):
    return (data or b"").decode("utf-8").splitlines(keepends=True)


def latest(name):
    return db.execute(
        "SELECT id, action, before, after FROM snapshots "
        "WHERE revision=? AND path=? ORDER BY id DESC LIMIT 1",
        (revision, name),
    ).fetchone()


def refresh():
    global revision
    revision = git("rev-parse", "HEAD").decode().strip()
    listing.delete(*listing.get_children())
    files.clear()
    tracked = set(git("ls-tree", "-r", "--name-only", "-z", revision).decode().split("\0"))
    names = tracked | set(git("ls-files", "--others", "--exclude-standard", "-z").decode().split("\0"))
    names.update(row[0] for row in db.execute(
        "SELECT DISTINCT path FROM snapshots WHERE revision=?", (revision,)
    ))
    pending = 0
    for name in sorted(names):
        if not (Path(name).suffix in {".py", ".md", ".sql", ".txt", ".yml", ".yaml"}
                or name == "runner/dashboard.html"
                or Path(name).match("scenarios/*.json")
                or Path(name).match("scenarios/heldout/*.json")):
            continue
        path = target(name)
        old = git("show", f"{revision}:{name}") if name in tracked else None
        new = read(path)
        last = latest(name)
        status = "Review"
        if last:
            _, action, previous, result = last
            if new == result:
                if not show_reviewed.get():
                    continue
                status = action
                old = previous
            else:
                old = result
        if status == "Review":
            if old == new or (old is not None and new is not None and
                              old.replace(b"\r\n", b"\n") == new.replace(b"\r\n", b"\n")):
                continue
            pending += 1
            if old is None:
                status = "New"
            elif new is None:
                status = "Deleted"
        files[name] = (old, new, last, status)
        listing.insert("", "end", iid=name, text=name, values=(status,))
    summary.set(f"{pending} pending    /    {revision[:7]}    /    Saved files only")
    keep_all.config(text=f"Keep All ({pending})", state="normal" if pending else "disabled")
    first = next((n for n in files if files[n][3] not in ("Kept", "Undone")), None)
    if files:
        listing.selection_set(first or next(iter(files)))
    render()


def render(event=None):
    view.config(state="normal")
    view.delete("1.0", "end")
    for button in buttons:
        button.config(state="disabled")
    if not listing.selection():
        heading.set("No pending changes")
    else:
        name = listing.selection()[0]
        old, new, last, status = files[name]
        heading.set(f"{name}    /    {status}")
        if status == "Undone":
            restore.config(state="normal")
            # Show the changes that Restore would bring back.
            old, new = new, old
        else:
            undo.config(state="normal")
            if status != "Kept":
                keep.config(state="normal")
        for line in difflib.unified_diff(lines(old), lines(new), "Before", "After", n=4):
            tag = {"+": "added", "-": "removed", "@": "section"}.get(line[0], "")
            view.insert("end", line.rstrip("\r\n") + "\n", tag)
    view.config(state="disabled")


def accept(names):
    # Record exactly the versions displayed, or leave the whole batch pending.
    with db:
        db.execute("BEGIN IMMEDIATE")
        if git("rev-parse", "HEAD").decode().strip() != revision:
            raise ValueError("The project revision changed. Refresh before keeping changes.")
        for name in names:
            old, new, last, status = files[name]
            if status in ("Kept", "Undone"):
                continue
            if latest(name) != last or read(target(name)) != new:
                raise ValueError(f"{name} changed. Nothing was accepted. Refresh and review again.")
            db.execute(
                "INSERT INTO snapshots(revision,path,action,before,after) VALUES (?,?,?,?,?)",
                (revision, name, "Kept", old, new),
            )
    refresh()
    if listing.selection():
        listing.see(listing.selection()[0])


def apply(action):
    name = listing.selection()[0]
    old, new, last, status = files[name]
    path = target(name)
    change = "Remove this new file" if old is None else "Replace the whole file"
    if not messagebox.askokcancel(
        "Restore change" if action == "Restored" else "Undo change",
        f"{change}?\n\n{name}\n\nThis affects all edits shown, including yours. "
        "Save any open editor changes first. A backup is saved locally.",
    ):
        return
    if (git("rev-parse", "HEAD").decode().strip() != revision or latest(name) != last
            or read(target(name)) != new):
        messagebox.showwarning("Changed since review", "Refresh and review the latest changes first.")
        return
    result, baseline = old, new
    # Save both versions durably before making any worktree change.
    with db:
        db.execute(
            "INSERT INTO snapshots(revision,path,action,before,after) VALUES (?,?,?,?,?)",
            (revision, name, "Kept" if action == "Restored" else action, baseline, result),
        )
    if result is None:
        path.unlink()
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(result)
        os.replace(tmp.name, path)
    refresh()
    if action == "Undone" and listing.exists(name):
        listing.selection_set(name)
    if listing.selection():
        listing.see(listing.selection()[0])


root = tk.Tk()
root.title("Agent Reliability Workbench   |   Review changes")
root.geometry("1120x735")
root.minsize(810, 480)
root.report_callback_exception = lambda kind, error, trace: messagebox.showerror("Review", str(error))
files = {}
summary, heading = tk.StringVar(), tk.StringVar()
show_reviewed = tk.BooleanVar(value=False)
bar = ttk.Frame(root, padding=12)
bar.pack(fill="x")
ttk.Label(bar, text="Review changes", font=("Segoe UI", 15, "bold")).pack(side="left")
ttk.Label(bar, textvariable=summary, padding=12).pack(side="left")
ttk.Button(bar, text="Refresh", command=refresh).pack(side="right")
keep_all = ttk.Button(bar, text="Keep All", command=lambda: accept(files), state="disabled")
keep_all.pack(side="right", padx=6)
ttk.Checkbutton(bar, text="Show reviewed", variable=show_reviewed,
                command=refresh).pack(side="right", padx=6)
footer = ttk.Frame(root, padding=10)
footer.pack(side="bottom", fill="x")
ttk.Label(footer, text="Closing leaves changes on disk. Undo reverts the whole file.").pack(side="left")
keep = ttk.Button(footer, text="Keep", command=lambda: accept(listing.selection()))
undo = ttk.Button(footer, text="Undo file", command=lambda: apply("Undone"))
restore = ttk.Button(footer, text="Restore", command=lambda: apply("Restored"))
buttons = (keep, undo, restore)
for button in buttons:
    button.pack(side="right", padx=4)
listing = ttk.Treeview(root, columns=("state",), selectmode="browse")
listing.heading("#0", text="File")
listing.heading("state", text="Status")
listing.column("#0", width=218)
listing.column("state", width=75)
listing.pack(side="left", fill="y", padx=8)
listing.bind("<<TreeviewSelect>>", render)
ttk.Label(root, textvariable=heading, padding=6, font=("Segoe UI", 11, "bold")).pack(fill="x")
view = tk.Text(root, wrap="none", font=("Consolas", 11), bg="#101923", fg="#e3eaf2", padx=10, pady=8)
for axis, side, fill in [("y", "right", "y"), ("x", "bottom", "x")]:
    scroll = ttk.Scrollbar(root, orient="vertical" if axis == "y" else "horizontal",
                           command=getattr(view, axis + "view"))
    scroll.pack(side=side, fill=fill)
    view.configure(**{axis + "scrollcommand": scroll.set})
view.pack(fill="both", expand=True)
view.tag_config("added", foreground="#a2f5bc", background="#103529")
view.tag_config("removed", foreground="#ffb7ba", background="#4b232e")
view.tag_config("section", foreground="#86c9ff")
root.after(10, refresh)
root.mainloop()
