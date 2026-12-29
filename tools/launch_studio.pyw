"""Double-click launcher for the local Windows demo. No system-wide server."""
import os
from pathlib import Path
import sys
from threading import Thread
import tkinter as tk
from tkinter import messagebox, ttk
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
URL = "http://127.0.0.1:8765/"
sys.path.insert(0, str(ROOT))
# pythonw has no console streams. The CLI runners also print progress.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = sys.stdout


def main():
    window = tk.Tk()
    window.title("Agent Reliability Workbench")
    window.resizable(False, False)
    frame = ttk.Frame(window, padding=22)
    frame.pack()
    status = tk.StringVar(value="Starting the local simulator…")
    ttk.Label(frame, text="Agent Workbench", font=("Segoe UI", 16, "bold")).pack(anchor="w")
    ttk.Label(frame, textvariable=status, width=51).pack(anchor="w", pady=(6, 18))
    window.update_idletasks()

    try:
        import httpx
        import uvicorn
        from runner.studio import make_app
        try:
            response = httpx.get(URL + "api/health", timeout=1, trust_env=False)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            # Windows may time out before reporting a closed loopback port.
            pass
        else:
            if response.json().get("app") == "agent-reliability-workbench":
                webbrowser.open(URL)
                window.destroy()
                return
            raise RuntimeError("Port 8765 is in use.")
        config = uvicorn.Config(make_app(), host="127.0.0.1", port=8765, log_config=None,
                                access_log=False)
        server = uvicorn.Server(config)
    except Exception as exc:
        messagebox.showerror("Workbench could not start",
                             f"{exc}\nCheck local setup and port 8765.", parent=window)
        window.destroy()
        return

    thread = Thread(target=server.run)
    thread.start()

    def stop():
        server.should_exit = True
        status.set("Stopping after active requests finish…")
        stop_button.configure(state="disabled")
        open_button.configure(state="disabled")

    def check():
        if not thread.is_alive():
            if not server.started and not server.should_exit:
                messagebox.showerror("Workbench", "Startup failed. Check port 8765.", parent=window)
            window.destroy()
            return
        if server.started and not server.should_exit and open_button.instate(["disabled"]):
            status.set("Running locally. Keep this window open during the demo.")
            open_button.configure(state="normal")
            webbrowser.open(URL)
        window.after(300, check)

    open_button = ttk.Button(frame, text="Open in browser", command=lambda: webbrowser.open(URL),
                             state="disabled")
    open_button.pack(side="left")
    stop_button = ttk.Button(frame, text="Stop workbench", command=stop)
    stop_button.pack(side="right")
    window.protocol("WM_DELETE_WINDOW", stop)
    window.after(100, check)
    window.mainloop()


if __name__ == "__main__":
    main()

