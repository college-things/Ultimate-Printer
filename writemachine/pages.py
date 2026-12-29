"""A text longer than a page: write, ask for the next page, look at it, go on. See docs/PAGES.md.

From the end of one page to the end of the countdown before the next nothing here moves the machine: a person's hands
are on the bed. All photos in between are `station.glance`, which does not move either.
"""
from __future__ import annotations

import math
import shutil
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from . import again, feel, legacy, station
from .phone import PhoneError
from .registration import Camera

STEADY = 3                      # photos in a row that must show the same new page without a hand
COUNTDOWN_S = 5
NEVER = ("hand", "empty", "dark")  # what no person can talk the machine out of
SHIFT_MM = 1.0                  # a page that lies still moves less than this between two photos
CROOKED_DEG = 4.0
FULL = 0.92                     # share of the rows with writing
REMIND_S = 30
LOOK_AGAIN_S = 0.8
TURNS = 3                       # times the page turner may try before a person is called


def look(photo: np.ndarray, before: np.ndarray | None) -> dict:
    from . import seeing
    return seeing.look(photo, Camera.load(station.CAMERA), before)


def word(seen: dict) -> str:
    """What the camera saw, as the one word that decides."""
    if seen["sees"] != "page":
        return seen["sees"]
    if seen.get("same_as_before"):
        return "same"
    if abs(seen.get("turned") or 0) > CROOKED_DEG:
        return "crooked"
    return "full" if (seen.get("written") or 0) >= FULL else "new"


def _shift(a: dict | None, b: dict) -> float:
    if not a or not a.get("corners") or not b.get("corners"):
        return math.inf
    return float(np.linalg.norm(np.array(a["corners"]) - np.array(b["corners"]), axis=1).max())


class Pages:
    """One run over one or many pages. `phase` is what the window shows; the engine owns the thread it runs in."""

    def __init__(self, folder: Path, text: str, plan: dict, report: dict, everything: bool, progress, wait=time.sleep,
                 document: Path | None = None, sheet: int = 1, sheets: int = 1):
        """`plan` is how the pages after the first are laid out. A `document` from the page editor has its sheets instead of a
        text that goes on. With `felt` in the plan every page is felt with the pen before it is written (feel.py)."""
        self.folder, self.text, self.plan, self.report, self.everything = folder, text, plan, report, everything
        self.document, self.sheet, self.sheets = document, sheet, sheets
        self.feeling: dict | None = None
        self.gaps, self.note = 0, ""                      # places being gone over once more, and what is to be said of them
        self.progress, self.wait = progress, wait
        self.phase = ""
        self.number, self.written = 1, 0
        self.swap: dict | None = None
        self.call = ""                  # why a person has to change the page although there is a page turner
        self.job: dict = {"state": "idle"}
        self.rest = self._rest()
        self.taps: int | None = None
        self.clicks: tuple[int, int] | None = None        # on the board's button: clicks, stops
        self.stopped, self.enough, self.asked = threading.Event(), threading.Event(), threading.Event()

    # --- what is shown

    def _rest(self) -> str:
        path = self.folder / "rest.txt"
        return path.read_text().strip() if path.exists() else ""

    def more(self) -> bool:
        """Whether something is left for another page."""
        return self.sheet < self.sheets if self.document else bool(self.rest)

    def total(self) -> int:
        if self.document:
            return self.number + (self.sheets - self.sheet if self.everything else 0)
        on_page = max(1, len(self.text) - len(self.rest))
        return self.number + (math.ceil(len(self.rest) / on_page) if self.everything else 0)

    def state(self) -> dict:
        minutes = self.report.get("minutes") or 0
        this = 0 if self.written >= self.number else minutes * (100 - (self.job.get("percent") or 0)) / 100
        return {"now": self.number, "total": self.total(), "written": self.written, "rest_characters": len(self.rest),
                "minutes_left": round(this + minutes * (self.total() - self.number)), "feeling": self.feeling, "gaps": self.gaps,
                "rest_text": self.rest if self.phase != "write" else ""}

    # --- the run

    def run(self) -> None:
        refused = ""
        while True:
            self.phase = "write"
            try:
                if not refused:
                    self._write()
            except legacy.Stopped:
                self.job = {"state": "stopped"}
                self._told(self.job)
            except ValueError as error:                   # the new page was moved in the last moment: nothing is written yet
                if self.number == 1 or isinstance(error, legacy.PlotterError):
                    raise
                refused, self.number, self.rest = str(error), self.number - 1, self.text
                self.sheet -= 1
                self.job = {"state": "done", "percent": 100}
            if self.job["state"] != "done" or self.stopped.is_set():
                self.phase = ""
                return
            if not (self.everything and self.more()) or not self._next_page(refused):
                break
            refused = ""
        self.phase = "" if self.stopped.is_set() or not self.everything else "finished"
        station.show("M70 S4", "M300 K4")

    def _write(self) -> None:
        if self.plan.get("felt"):
            self.phase, self.feeling = "feel", {"round": 0, "rounds": 0, "found": 0, "spots": 0}
            def told(*now) -> None:
                if self.stopped.is_set():                 # asked for during the photo, when there was no motion to stop
                    raise legacy.Stopped("stopped while feeling the paper")
                self.feeling = dict(zip(("round", "rounds", "found", "spots"), now))

            feel.feel(self.folder, told)
            self.phase, self.feeling = "write", None
        self.job = station.write(self.folder / "job.gcode", self._told, self.number, self.total(), stopped=self.stopped.is_set)
        self._told(self.job)
        if self.job["state"] == "failed":
            station.show("M300 K5")
            raise RuntimeError(self.job.get("error", "writing failed"))
        photo = station.photograph(self.folder / "written.jpg")
        cv2.imwrite(str(self.folder / "written.jpg"), photo)
        if self.job["state"] == "done":
            self.written = self.number
            photo = self._again(photo)
            shutil.copy(self.folder / "written.jpg", self.folder / f"written-{self.number}.jpg")
            if self.plan.get("felt") and (self.folder / "touches.json").exists():
                by = station.slid(self.folder, photo)
                feel.settle(self.folder, photo, (0.0, 0.0) if by is None else by)

    def _again(self, photo):
        """Goes over what the pen skipped. The page is written by now, so nothing that goes wrong here takes that back."""
        if not (self.folder / "strokes.json").exists() or self.stopped.is_set():
            return photo
        try:
            what = again.go_over(self.folder, photo, lambda gaps: setattr(self, "gaps", gaps), self.stopped.is_set)
        except (ValueError, RuntimeError, OSError, KeyError) as error:
            self.note = f"what the pen skipped was not gone over: {error}"
            return photo
        finally:
            self.gaps = 0
        if what["state"] == "stopped":
            self.stopped.set()
        elif what["empty"]:
            self.note = "a large part of the page has no ink: is the pen open and full?"
        elif what["left"]:
            self.note = f"{what['left']} places on the page still have no ink"
        now = cv2.imread(str(self.folder / "written.jpg"))
        return photo if now is None else now

    def _told(self, job: dict) -> None:
        self.job = dict(job)
        self.progress(self.job)

    def _next_page(self, refused: str = "") -> bool:
        """Waits for a person to change the page and lays the rest of the text out on it. False if that was enough."""
        before = cv2.imread(str(self.folder / "written.jpg"))
        self.taps, self.clicks = self._taps(), station.presses()   # `refused` is what was wrong with the page that lies there
        self.call = "" if refused else self._turn(before)
        while True:
            photo = self._await_page(before, refused)
            if photo is None:
                return False
            self.phase = "look"
            station.show("M70 S2", "M300 K2")
            path = self.folder / "bed.jpg"
            cv2.imwrite(str(path), photo, [cv2.IMWRITE_JPEG_QUALITY, 95])
            station.follow_phone(photo)                   # whoever changes the page may have touched it
            text = self.folder / "text.txt"
            text.write_text("" if self.document else self.rest)
            try:
                if self.document:
                    report = station.prepare_document(self.document, self.folder, self.sheet + 1, photo_path=path, after=self.report, **self.plan)
                else:
                    report = station.prepare(text, self.folder, photo_path=path, **self.plan)
            except (ValueError, RuntimeError) as error:
                if isinstance(error, legacy.PlotterError):
                    raise
                refused = str(error)
                station.show("M300 K5")
                continue
            if self._count_down(photo):
                self.text, self.report, self.rest = self.rest, report, self._rest()
                self.number += 1
                self.sheet += 1
                self.swap, self.job = None, {"state": "idle"}
                return True
            if self.stopped.is_set() or self.enough.is_set():
                return False
            refused = ""

    def _turn(self, before: np.ndarray) -> str:
        """Lets the page turner change the page, if there is one. Whatever comes of it, `_await_page` looks at the bed next
        as if a person had done it. Two leaves turned at once look like one: a blank page either way."""
        if not station.turns_pages():
            return ""
        self.phase = "swap"
        for attempt in range(1, TURNS + 1):
            self.swap = {"sees": "same", "steady": 0, "steady_needed": STEADY, "ready_in": None, "hint": f"turning the page, try {attempt}"}
            if self._over():
                return ""
            try:
                if word(look(station.glance(self.folder / "swap.jpg"), before)) != "same":
                    return ""                             # a hand is there, or somebody has changed the page already
                station.turn_page(attempt)
                self.wait(LOOK_AGAIN_S)
                if word(look(station.glance(self.folder / "swap.jpg"), before)) != "same":
                    return ""
            except (legacy.PlotterError, PhoneError, OSError):
                break
        return "" if self._over() else "the page turner did not get hold of the page: change it by hand"

    def _taps(self) -> int | None:
        """The red button on the phone."""
        try:
            return station.eye().status().get("stop_pressed")
        except (PhoneError, OSError):
            return None

    def _over(self) -> bool:
        """Asked at every look: the phone's red button and the board's own count also while nothing moves."""
        taps = self._taps()
        if taps is not None and self.taps is not None and taps != self.taps:
            self.stopped.set()
        now = station.presses()
        if now and self.clicks and now != self.clicks:
            (self.stopped if now[1] > self.clicks[1] else self.asked).set()
        self.clicks = now or self.clicks
        return self.stopped.is_set() or self.enough.is_set()

    def _await_page(self, before: np.ndarray, refused: str) -> np.ndarray | None:
        self.phase = "swap"
        self.asked.clear()
        self.swap = {"sees": "unsure", "steady": 0, "steady_needed": STEADY, "ready_in": None, "hint": refused or self.call}
        station.show("M70 S1", f"M117 Page {self.number} of {self.total()}", *([] if refused else ["M300 K1"]))
        steady, last, reminded = 0, None, time.monotonic()
        while not self._over():
            hint = refused or self.call
            try:
                photo = station.glance(self.folder / "swap.jpg")
                seen = look(photo, before)
                what = word(seen)
            except (PhoneError, OSError) as error:        # the phone may be bumped or unplugged while the page is changed
                photo, seen, what, hint = None, {}, "unsure", str(error)
            steady = 0 if what != "new" else steady + 1 if _shift(last, seen) < SHIFT_MM else 1
            last = seen
            if refused and what != "new":
                refused = ""                              # that page has been taken away
            self.swap = {"sees": what, "steady": steady, "steady_needed": STEADY, "ready_in": None, "hint": hint}
            # A person who says the page is ready is believed about the page, never about a hand that is still there.
            if photo is not None and (steady >= STEADY and not refused or self.asked.is_set() and what not in NEVER):
                return photo
            if time.monotonic() - reminded > REMIND_S:
                reminded = time.monotonic()
                station.show("M300 K1")
            self.wait(LOOK_AGAIN_S)
        return None

    def _count_down(self, page: np.ndarray) -> bool:
        """Five seconds in which a hand, a page that moves or a stop call it off."""
        self.phase = "starting"
        camera = Camera.load(station.CAMERA)
        for left in range(COUNTDOWN_S, 0, -1):
            began = time.monotonic()
            self.swap = {**(self.swap or {}), "ready_in": left, "hint": ""}
            station.show(f"M70 S3 R{left}", "M300 K3")
            try:
                photo = station.glance(self.folder / "swap.jpg")
            except (PhoneError, OSError):
                return False
            sees = look(photo, None)["sees"]
            if sees in NEVER or sees != "page" and not self.asked.is_set() or station.moved(page, photo, camera) > SHIFT_MM:
                return False
            self.wait(max(0.0, 1 - (time.monotonic() - began)))
            if self._over():
                return False
        return True
