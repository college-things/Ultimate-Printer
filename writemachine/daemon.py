"""Holds the plotter's serial port open between commands.

Opening the port restarts the board, which forgets where it is. So one process opens it once and answers on a
local socket; everything else (the wm commands, Claude) talks to that. One JSON object per line each way.

  python -m writemachine.daemon --port /dev/cu.usbserial-XXXX
"""
from __future__ import annotations

import argparse
import json
import socket
import socketserver
import threading
import time
from pathlib import Path

from . import legacy

SOCKET = Path(__file__).resolve().parent.parent / "out" / "plotter.sock"


class Plotter:
    def __init__(self, port):
        self.link = legacy.Link(port, reply_timeout=150)
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.job = {"state": "idle"}
        # The board lets its motors go after ten idle minutes and still calls itself homed; the bed may have been pushed.
        self.slept = False

    def handle(self, ask: dict) -> dict:
        what = ask.get("do")
        if what == "status":
            return {"job": self.job, "slept": self.slept}
        if what == "stop":
            self.stop.set()
            return {"stopping": self.job["state"] == "writing"}
        if self.job["state"] == "writing":
            raise RuntimeError("a job is running: wait or send stop")
        if what == "send":
            with self.lock:
                return {"replies": [self._send(line) for line in ask["lines"]]}
        if what == "run":
            self.link.pen_up = ask["pen_up"]
            self.stop.clear()
            self.link.repeats = 0
            self.job = {"state": "writing", "percent": 0, "started": time.time()}
            threading.Thread(target=self._run, args=(ask["lines"], ask.get("later")), daemon=True).start()
            return {"started": True}
        raise RuntimeError(f"unknown request {what}")

    def _send(self, line: str) -> list[str]:
        reply = self.link.send(line)
        if any("auto-disabled" in said for said in reply):
            self.slept = True
        if line.startswith("G28 Z") or line.startswith("G92 Z") and line.endswith("S1"):
            self.slept = False                            # `station.home` ends with the one, `station.resume` starts with the other
        return reply

    def _run(self, lines: list[str], later: list[str] | None = None) -> None:
        """`later` is the rest of the same page, sent after a look at the sheet: it is kept, and not forgotten in between."""
        from . import carry_on
        page = later is not None or any(line.startswith("M73") for line in lines)     # not a test or a touch: worth going on with after a power cut

        def told(i: int, n: int) -> None:
            self.job.update(percent=100 * i // n)
            if page:
                carry_on.reached(i)

        try:
            if page:
                carry_on.keep(carry_on.whole(lines, later))
            with self.lock:
                self.link.stream(lines, progress=told, should_stop=self.stop.is_set)
            if page and not later:
                carry_on.forget()
            self.job.update(state="done", percent=100)
        except legacy.Stopped:
            if page:
                carry_on.forget()
            self.job.update(state="stopped")
        except Exception as error:
            self.job.update(state="failed", error=str(error))
        self.job["repeats"] = self.link.repeats           # lines damaged on the way to the board and sent again
        self.job["seconds"] = round(time.time() - self.job["started"], 1)


def ask(request: dict, timeout: float = 200) -> dict:
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(timeout)
        try:
            s.connect(str(SOCKET))
        except OSError as error:
            raise legacy.PlotterError("the plotter daemon is not running: wm connect") from error
        s.sendall((json.dumps(request) + "\n").encode())
        reply = json.loads(s.makefile().readline())
    if "error" in reply:
        raise legacy.PlotterError(reply["error"])
    return reply


class DaemonLink:
    """Stands in for legacy.Link, with the port held by the daemon: the tools and the commands can take turns."""

    def __init__(self, pen_up: str, sleep=time.sleep):
        self.pen_up, self.sleep = pen_up, sleep

    def send(self, line: str) -> list[str]:
        return ask({"do": "send", "lines": [line]})["replies"][0]

    def stream(self, lines: list[str], progress=None, should_stop=None) -> int:
        ask({"do": "run", "lines": lines, "pen_up": self.pen_up})
        while True:
            self.sleep(0.5)
            if should_stop and should_stop():
                ask({"do": "stop"})
            job = ask({"do": "status"})["job"]
            if progress:
                progress(job["percent"], 100)
            if job["state"] == "stopped":
                raise legacy.Stopped("stopped")
            if job["state"] == "failed":
                raise legacy.PlotterError(job["error"])
            if job["state"] == "done":
                return len(lines)


def serve(port, path: Path = SOCKET) -> socketserver.ThreadingUnixStreamServer:
    """`port` is a serial port, or a plotter that answers by itself (wireless.py)."""
    plotter = port if hasattr(port, "handle") else Plotter(port)

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            try:
                reply = plotter.handle(json.loads(self.rfile.readline()))
            except OSError as error:
                # The cable was pulled. The port is dead even when it is back in, and whoever connects next needs a new one.
                path.unlink(missing_ok=True)
                threading.Thread(target=server.shutdown, daemon=True).start()
                reply = {"error": f"the plotter's cable was unplugged: connect again ({error})"}
            except Exception as error:
                reply = {"error": str(error)}
            self.wfile.write((json.dumps(reply) + "\n").encode())

    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    server = socketserver.ThreadingUnixStreamServer(str(path), Handler)
    server.daemon_threads = True
    path.chmod(0o600)
    return server


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default="")
    port = parser.parse_args().port or legacy.find_ports()[0]
    if port == "pixel":
        from . import wireless
        plotter = wireless.PixelPlotter()
        plotter._reach()                                  # opens the app if need be
        plotter.handle({"do": "status"})                  # and the plotter is there
        server = serve(plotter)
    elif port == "wifi":
        from . import wireless
        known = wireless.configured()
        if known is None:
            raise SystemExit("no Wi-Fi plotter is set up: wm wifi")
        plotter = wireless.WirelessPlotter(known["host"], known["key"])
        plotter.handle({"do": "status"})                  # there, and the key is right
        server = serve(plotter)
    else:
        server = serve(legacy.open_port(port))
    print(f"holding {port}", flush=True)
    try:
        server.serve_forever()
    finally:
        SOCKET.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
