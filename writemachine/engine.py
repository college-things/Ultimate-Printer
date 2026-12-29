"""One owner for the plotter, the phone and the job: the Mac app and scripts ask it, it decides what is allowed.

  python -m writemachine.engine            listens on http://127.0.0.1:8770

  GET  /state          everything the window shows, as JSON
  GET  /picture/NAME   live, bed, preview, written, swap
  POST /do             {"action": "...", ...}; answers at once, the result shows up in /state

One action runs at a time; `stop` always gets through, and `continue` and `finish` while a new page is waited for (docs/PAGES.md). Only this Mac can reach it, and web pages are turned away.
"""
from __future__ import annotations

import base64
import binascii
import json
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2

from . import carry_on, daemon, legacy, station
from .pages import Pages
from .phone import PhoneError

PORT = 8770
LARGEST = 24 << 20               # bytes asked for at once: a paper with drawings, or a photo
PICTURES = ("bed", "preview", "written", "swap")


class Refused(Exception):
    pass


class Engine:
    def __init__(self, folder: Path = station.OUT / "job"):
        self.folder = folder
        self.lock = threading.Lock()
        self.doing = ""                 # the running action
        self.error = ""
        self.said = ""
        self.page: dict | None = None
        self.report: dict | None = None
        self.seen_plotter = {"connected": False, "homed": False}
        self.seen_phone: dict = {"connected": False}
        self.job: dict = {"state": "idle"}
        self.pencil_in = False
        self.pages: Pages | None = None # the pages being written, or those written last
        self.laid_out: dict = {}        # how the text was asked to be laid out, for the pages after the first
        self.sheets: dict = {}          # for a paper from the page editor: the document, which sheet, how many there are
        self.port = ""                  # where a plotter is plugged in

    # --- what the window shows

    def watch(self) -> None:
        """Asks the devices how they are, a few seconds apart, so /state never waits for a cable."""
        while True:
            self.look()
            self.plugged_in()
            time.sleep(3)

    def plugged_in(self) -> None:
        """A plotter whose cable has just been plugged in is connected by itself; nothing moves by that. Once for every time
        it is plugged in: if that fails the window has a button."""
        try:
            ports = legacy.find_ports()
        except (ImportError, OSError):
            return
        port, before = ports[0] if len(ports) == 1 else "", self.port
        self.port = port
        if port and port != before and not self.seen_plotter["connected"] and not self.doing:
            try:
                self.do({"action": "connect", "port": port})
            except Refused:
                pass

    def look(self, finished: bool = False) -> None:
        try:
            state = daemon.ask({"do": "status"}, timeout=5)
            homed = self.seen_plotter["homed"]
            if (finished or not self.doing) and state["job"]["state"] != "writing":
                homed = station.homed()
            self.seen_plotter = {"connected": True, "homed": homed}
        except (legacy.PlotterError, OSError, ValueError):
            self.seen_plotter = {"connected": False, "homed": False}
        try:
            phone = station.eye().status()
            self.seen_phone = {"connected": True, "locked": phone.get("focus_locked"), "battery": phone.get("battery_percent"),
                               "trouble": phone.get("trouble")}
        except (PhoneError, OSError) as error:
            self.seen_phone = {"connected": False, "trouble": str(error)}

    def stage(self) -> str:
        if self.doing:
            if self.doing == "carry_on":
                return "write"
            return self.pages.phase or self.doing if self.doing == "write" and self.pages else self.doing
        if not self.seen_plotter["connected"]:
            return "disconnected"
        if not self.seen_plotter["homed"]:
            return "not_homed"
        if self.pages is not None and self.pages.phase == "finished":
            return "finished"
        if self.report is not None:
            return "planned"
        return "page" if self.page is not None else "homed"

    def state(self) -> dict:
        pictures = {}
        for name in PICTURES:
            try:
                pictures[name] = (self.folder / f"{name}.jpg").stat().st_mtime
            except OSError:                               # not there, or taken away for the next page this very moment
                pass
        return {"stage": self.stage(), "error": self.error, "said": self.said, "plotter": self.seen_plotter, "phone": self.seen_phone,
                "calibrated": station.CAMERA.exists(), "pencil": self.pencil(), "lift_speed": station.Pen.load().lift_speed,
                "cut_off": carry_on.waiting(), "long_pen": station.too_long(), "port": self.port,
                "page": self.page, "report": self.report, "job": self.job, "pictures": pictures,
                "pages": self.pages.state() if self.pages else None, "swap": self.pages.swap if self.pages and self.doing else None}

    def pencil(self) -> str:
        """none: put it in; set: it is in, try it; learned: where its tip is and when it touches is known."""
        return "learned" if station.Pen.load().touched_mm is not None else "set" if self.pencil_in else "none"

    def picture(self, name: str) -> bytes | None:
        if name == "live":
            return station.eye().preview_frame()
        path = self.folder / f"{name}.jpg"
        return path.read_bytes() if name in PICTURES and path.exists() else None

    # --- what it does

    def do(self, ask: dict) -> None:
        action = ask.get("action", "")
        if action == "stop":
            if self.pages is not None and self.doing == "write":
                self.pages.stopped.set()
            daemon.ask({"do": "stop"}, timeout=5)
            return
        if action in ("continue", "finish"):
            if self.stage() not in ("swap", "look", "starting"):
                raise Refused("no page is being waited for")
            (self.pages.asked if action == "continue" else self.pages.enough).set()
            return
        run = getattr(self, f"_{action}", None) if action in ACTIONS else None
        if run is None:
            raise Refused(f"unknown action {action}")
        if action == "write" and self.report is None:
            raise Refused("lay the text out first")
        with self.lock:
            if self.doing:
                raise Refused(f"busy: {self.doing}")
            self.pages = None
            self.doing, self.error, self.said = action, "", ""
        threading.Thread(target=self._guarded, args=(run, ask), daemon=True).start()

    def _guarded(self, run, ask: dict) -> None:
        try:
            if ask["action"] not in ("connect", "plan") and self.seen_plotter["connected"]:
                station.release()
            run(ask)
        except Exception as error:
            self.error = str(error) or type(error).__name__
        self.look(finished=True)                          # before the next action may start
        self.doing = ""

    def _connect(self, ask) -> None:
        station.connect(ask.get("port", ""))

    def _home(self, ask) -> None:
        if ask.get("clear") is not True:
            raise Refused("say first that the plate is free on the right")
        self.page = self.report = None
        station.home(ask.get("pen_out") is True)

    def _resume(self, ask) -> None:
        if ask.get("still") is not True:
            raise Refused("say first that nothing moved the head")
        station.resume()

    def _calibrate(self, ask) -> None:
        found = station.calibrate()
        self.said = f"{found['plate_off_square_mm']} mm"

    def _find(self, ask) -> None:
        self.page = self.report = None
        self.page = station.find_page(self.folder)

    def _set_pen(self, ask) -> None:
        station.set_pen(float(ask["paper"]), float(ask.get("x", 100)), float(ask.get("y", 100)))
        pen = station.Pen.load()                          # another pencil, or the same one at another height
        pen.touched_mm = None
        pen.save()
        self.pencil_in = True

    def _park(self, ask) -> None:
        station.park()

    def _test_pen(self, ask) -> None:
        found = station.test_strokes(self.folder.parent / "pen", float(ask["paper"]), float(ask["x"]), float(ask["y"]))
        if found["touch"] is None:
            raise RuntimeError("the pencil did not reach the paper: put it in again, a little lower")
        station.learn_pen(found, float(ask["paper"]))
        self.said = json.dumps(found)

    def _test_lifts(self, ask) -> None:
        found = station.test_lifts(float(ask.get("speed", 10)))
        self.said = json.dumps(found)
        if not found["kept"]:
            raise RuntimeError(f"at {found['speed']:g} mm/s the lift lost {abs(found['off_mm'])} mm: the old speed stays")

    def _plan(self, ask) -> None:
        if ask.get("document") is not None:
            return self._plan_document(ask)
        if not ask.get("text", "").strip():
            raise Refused("there is no text")
        self.report = None
        self.folder.mkdir(parents=True, exist_ok=True)
        text = self.folder / "text.txt"
        text.write_text(ask["text"])
        self.laid_out = {"hand": ask.get("hand", ""), "size": float(ask.get("size", 1)), "width": float(ask.get("width", 1)),
                         "lines": float(ask.get("lines", 1)), "seed": int(ask.get("seed", 1))}
        self.sheets = {}
        if ask.get("felt") is True:
            self.laid_out["felt"] = True
        if ask.get("touches"):                            # the plate and the straps tilt the next page like this one
            self.laid_out["touches"] = [tuple(float(v) for v in touch) for touch in ask["touches"]]
        self._planned(station.prepare(text, self.folder, rows=ask.get("rows", ""), height=ask.get("height"), **self.laid_out))

    def _plan_document(self, ask) -> None:
        document, sheet, felt = ask["document"], int(ask.get("sheet", 1)), ask.get("felt") is True
        if not isinstance(document, dict) or not document.get("items"):
            raise Refused("the paper is empty")
        self.report = None
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / "document.json"
        path.write_text(json.dumps(document, ensure_ascii=False))
        (self.folder / "text.txt").write_text("")
        self.laid_out = {"felt": True} if felt else {}
        self.sheets = {"document": path, "sheet": sheet, "sheets": max(sheet, int(ask.get("sheets", sheet)))}
        touches = [tuple(float(v) for v in touch) for touch in ask.get("touches") or []]
        self._planned(station.prepare_document(path, self.folder, sheet, height=ask.get("height"), touches=touches or None, felt=felt))
        # Lines are fewer than squares, so on ruled paper the same document may take more pages than its editor shows.
        self.sheets["sheets"] = max(sheet, int(self.report.get("sheets") or self.sheets["sheets"]))

    def _copy(self, ask) -> None:
        """A photo of a written squared page, to be written again square for square."""
        try:
            picture = base64.b64decode(str(ask.get("picture", "")).split(",")[-1], validate=True)
        except binascii.Error:
            picture = b""
        if not picture:
            raise Refused("there is no picture")
        self.report = None
        self.folder.mkdir(parents=True, exist_ok=True)
        path, felt = self.folder / "original", ask.get("felt") is True
        path.write_bytes(picture)
        (self.folder / "text.txt").write_text("")
        self.laid_out, self.sheets = {"felt": True} if felt else {}, {}
        self._planned(station.copy(path, self.folder, felt=felt))

    def _planned(self, report: dict) -> None:
        self.report = report
        if report.get("unchecked"):
            self.said = "the words were not read back: some may be hard to read"

    def _forget(self, ask) -> None:
        carry_on.forget()

    def _carry_on(self, ask) -> None:
        self.page = self.report = None
        awake = subprocess.Popen(["/usr/bin/caffeinate", "-i"])
        try:
            self.job = carry_on.carry_on(self.folder, lambda job: setattr(self, "job", dict(job)))
            if self.job["state"] == "failed":
                raise RuntimeError(self.job.get("error", "writing failed"))
            station.photograph(self.folder / "written.jpg")
        finally:
            awake.terminate()

    def _write(self, ask) -> None:
        # A page takes many minutes; a Mac that falls asleep would leave the pen on the paper until the board lifts it.
        awake = subprocess.Popen(["/usr/bin/caffeinate", "-i"])
        self.pages = Pages(self.folder, (self.folder / "text.txt").read_text().strip(), self.laid_out, self.report,
                           ask.get("all") is True, progress=lambda job: setattr(self, "job", job), **self.sheets)
        self.report = None                                # the same page must not be written over
        try:
            self.pages.run()
            self.said = self.pages.note
        finally:
            awake.terminate()


ACTIONS = {"connect", "home", "resume", "calibrate", "find", "set_pen", "park", "test_pen", "test_lifts", "plan", "copy", "write", "carry_on", "forget"}


def serve(engine: Engine, port: int = PORT) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *arguments):
            pass

        def _answer(self, code: int, body: bytes, kind: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _ours(self) -> bool:
            # A web page can send requests to this port too; it cannot hide its Origin or fake the Host.
            if self.headers.get("Origin") or self.headers.get("Host", "").split(":")[0] not in ("127.0.0.1", "localhost"):
                self._answer(403, b'{"error": "not for web pages"}')
                return False
            return True

        def do_GET(self):
            if not self._ours():
                return
            if self.path == "/state":
                return self._answer(200, json.dumps(engine.state()).encode())
            if self.path.startswith("/picture/"):
                try:
                    picture = engine.picture(self.path[9:].split("?")[0])
                except (PhoneError, OSError):
                    picture = None
                return self._answer(200, picture, "image/jpeg") if picture else self._answer(404, b"{}")
            self._answer(404, b"{}")

        def do_POST(self):
            if not self._ours():
                return
            try:
                ask = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), LARGEST)) or b"{}")
                if self.path != "/do" or not isinstance(ask, dict):
                    return self._answer(404, b"{}")
                engine.do(ask)
                self._answer(200, b"{}")
            except (Refused, legacy.PlotterError, ValueError) as error:
                self._answer(409, json.dumps({"error": str(error)}).encode())

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server


def main() -> None:
    engine = Engine()
    server = serve(engine)
    threading.Thread(target=engine.watch, daemon=True).start()
    print(f"engine on http://127.0.0.1:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
