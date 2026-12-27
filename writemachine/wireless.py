"""The plotter over Wi-Fi. Either it hangs on the Pixel's USB port and the Printer Eye app holds the serial line
(PixelPlotter), or an ESP8266 beside its board does (WirelessPlotter, firmware/wifi).

Both answer what daemon.Plotter answers, so the daemon passes requests on and nothing else has to know. A program goes
over whole before its first line is written: Wi-Fi that drops out in the middle of a page does not stop the pen.
"""
from __future__ import annotations

import http.client
import json
import re
import socket
import threading
import time
from pathlib import Path

CONFIG = Path(__file__).resolve().parent.parent / "config" / "wireless.json"   # {"host": …, "key": …}; not in git
PORT = 8771


def configured() -> dict | None:
    try:
        found = json.loads(CONFIG.read_text())
        return found if found.get("host") and found.get("key") else None
    except (OSError, ValueError):
        return None


def save(host: str, key: str) -> None:
    if not re.fullmatch(r"[0-9a-f]{16}", key):
        raise ValueError("the key has 16 characters, 0-9 and a-f: the ESP8266 says it over USB when it starts")
    CONFIG.parent.mkdir(exist_ok=True)
    CONFIG.touch(mode=0o600)
    CONFIG.chmod(0o600)
    CONFIG.write_text(json.dumps({"host": host, "key": key}) + "\n")


class WirelessPlotter:
    holder = "the ESP8266"

    def __init__(self, host: str, key: str, port: int = PORT):
        self.address, self.key = (host, port), key
        self.job, self.page, self.lock = {"state": "idle"}, False, threading.Lock()
        self.last: dict = {}
        self.later = False                                # the page goes on after the program that runs
        self.unheard = False                              # a page was running when it was last heard of

    def _ask(self, request: dict, body: bytes = b"", timeout: float = 200, tries: int = 3) -> dict:
        """OSError if it cannot be reached. Only reaching it is tried again: what was sent may have been done."""
        for left in range(tries - 1, -1, -1):
            try:
                line = socket.create_connection(self.address, timeout=4)
                break
            except OSError:
                if not left:
                    raise
                time.sleep(0.5)
        with line:
            line.settimeout(timeout)
            line.sendall((json.dumps({**request, "key": self.key}) + "\n").encode() + body)
            said = line.makefile().readline()
        if not said:
            raise ConnectionError("the ESP8266 broke off")
        reply = json.loads(said)
        if "error" in reply:
            raise RuntimeError(reply["error"])
        return reply

    def handle(self, ask: dict) -> dict:
        what = ask.get("do")
        if what == "status":
            return self._status()
        if what == "run":
            return self._run(ask)
        if what == "stop":
            try:
                return self._ask({"do": "stop"}, timeout=5, tries=6)
            except OSError as error:                      # not an OSError for the daemon: it must live to try again
                raise RuntimeError("no Wi-Fi to the plotter: hold its own button to stop it") from error
        return self._ask(ask)

    def _status(self) -> dict:
        from . import carry_on
        with self.lock:
            try:
                reply = self._ask({"do": "status"}, timeout=3, tries=1 if self.unheard else 2)
            except OSError:
                if self.job["state"] != "writing":
                    raise
                self.unheard = True                       # the page goes on without us
                return {**self.last, "job": dict(self.job), "signal": None}
            self.unheard = False
            job = reply["job"]
            if self.job["state"] == "writing" and job["state"] == "idle":
                job = {"state": "failed", "error": f"{self.holder} started anew: the page broke off"}
            if self.page:
                if job["state"] == "writing":
                    carry_on.reached(job.get("line", 0))
                elif job["state"] == "stopped" or job["state"] == "done" and not self.later:
                    carry_on.forget()
                if job["state"] != "writing":
                    self.page = False
            if "started" in self.job:
                job["started"] = self.job["started"]
            self.job, self.last = job, reply
            return {**reply, "job": dict(job)}

    def _run(self, ask: dict) -> dict:
        from . import carry_on
        if any("\n" in line or len(line) > 150 for line in ask["lines"]):
            raise RuntimeError("a line of the program is too long")
        later = ask.get("later")                         # the rest of the page, sent after a look at the sheet
        page = later is not None or any(line.startswith("M73") for line in ask["lines"])
        with self.lock:
            if page:
                carry_on.keep(carry_on.whole(ask["lines"], later))
            try:
                reply = self._hand_over(ask)
            except (RuntimeError, OSError):
                # Refused, or the answer was lost: then it may be writing all the same, and the next status says so.
                if page and not self._running():
                    carry_on.forget()
                    raise
                if not page:
                    raise
                reply = {"started": True}
            self.page, self.later, self.job = page, bool(later), {"state": "writing", "percent": 0, "started": time.time()}
            return reply

    def _hand_over(self, ask: dict) -> dict:
        body, total = ("\n".join(ask["lines"]) + "\n").encode("ascii"), 0
        for byte in body:
            total = (total * 31 + byte) & 0xFFFFFFFF
        return self._ask({"do": "run", "pen_up": ask["pen_up"], "bytes": len(body), "lines": len(ask["lines"]), "sum": total}, body, timeout=60)

    def _running(self) -> bool:
        try:
            return self._ask({"do": "status"}, timeout=3)["job"]["state"] == "writing"
        except (RuntimeError, OSError):
            return False


class PixelPlotter(WirelessPlotter):
    """The plotter on the Pixel's USB port. adb carries the requests, by cable or by Wireless debugging, as it does the photos."""
    holder = "the app on the phone"

    def __init__(self, eye=None):
        from .eyes import PixelEye
        super().__init__("", "")
        self.eye = eye or PixelEye()

    def _ask(self, request: dict, body: bytes = b"", timeout: float = 200, tries: int = 3) -> dict:
        """OSError if the phone cannot be reached. Nothing is sent twice: a move may have been made although its answer was lost."""
        from .phone import PhoneError
        try:
            connection = self.eye._connect(timeout)
            connection.request("POST", "/plotter", json.dumps(request), {"Content-Type": "application/json"})
            answer = connection.getresponse()
            reply = json.loads(answer.read())
        except (PhoneError, OSError, http.client.HTTPException, ValueError) as error:
            self.eye.port = 0                             # the way there may have changed: look for it anew
            raise ConnectionError(f"no way to the plotter on the phone ({error or type(error).__name__})") from error
        if answer.status != 200:
            raise RuntimeError(reply.get("error") or f"the phone answered {answer.status}")
        return reply

    def handle(self, ask: dict) -> dict:
        try:
            if ask.get("do") in ("send", "run"):          # finds the way first, while nothing can be done twice
                self._reach()
            return super().handle(ask)
        except OSError as error:                          # no OSError for the daemon: the board keeps its place, so it waits
            raise RuntimeError(str(error)) from error

    def _reach(self) -> None:
        try:
            self._ask({"do": "status"}, timeout=5)
        except OSError:
            self.eye._start()                             # opens the app
            self._ask({"do": "status"}, timeout=5)

    def _status(self) -> dict:
        reply = super()._status()
        if not reply.get("plotter") and reply["job"]["state"] in ("idle", "done"):
            raise RuntimeError("the plotter is not plugged into the phone")
        return reply

    def _hand_over(self, ask: dict) -> dict:
        return self._ask({"do": "run", "pen_up": ask["pen_up"], "lines": ask["lines"]}, timeout=60)


def on_pixel() -> bool:
    """Whether a phone is within reach and the plotter hangs on it."""
    from .eyes import PixelEye
    from .phone import PhoneError
    try:
        return PixelEye().status().get("plotter") is not None
    except (PhoneError, OSError):
        return False
