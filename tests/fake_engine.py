"""A stand-in for the engine, to try the Mac window without a machine, a phone or a person at the desk.

  .venv/bin/python tests/fake_engine.py --port 8791                      goes through every stage by itself after "write"
  .venv/bin/python tests/fake_engine.py --port 8791 --speed 10 --run     starts writing all pages at once, ten times faster

It answers GET /state, GET /picture/NAME and POST /do as docs/PAGES.md says, and one action more:
{"action": "scene", "name": "swap-hand"} holds the state of that name, for pictures of the window. It never moves anything.
"""
from __future__ import annotations

import argparse
import copy
import math
import sys
import threading
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from writemachine import engine as real  # noqa: E402

REST = ("Производная показывает, как быстро меняется функция. Если она положительна, функция растёт, если отрицательна, "
        "функция убывает. В точке, где производная равна нулю, может быть наибольшее или наименьшее значение. ") * 6
PAGES = 4
MINUTES = 9.0

# What the person at the desk does after each page: what the camera sees, and for how many seconds.
PERSON = {
    1: [("same", 5), ("hand", 6), ("empty", 2), ("hand", 4), ("new", 3)],
    2: [("same", 40), ("hand", 16), ("same", 8), ("hand", 4), ("crooked", 6), ("hand", 3), ("new", 3)],
    3: [("same", 3), ("dark", 6), ("hand", 4), ("full", 5), ("hand", 3), ("new", 3)],
}
REFUSED = "This page has no free rows left. Turn it over."


# --- pictures

def _scribble(photo: np.ndarray, rows: range, left: int, top: int, wide: int, seed: int) -> None:
    rng = np.random.default_rng(seed)
    for row in rows:
        x, y = left + 34, top + 40 + row * 30
        end = left + wide - (rng.integers(150, 330) if row % 6 == 5 else 96)
        while x < end:
            long = int(rng.integers(26, 80))
            t = np.linspace(0, 1, long)
            wave = np.sin(t * long * 0.62 + rng.uniform(0, 6)) * rng.uniform(4.5, 6.5) - np.maximum(0, np.sin(t * long * 0.13 + rng.uniform(0, 6)) - 0.8) * 40
            line = np.stack([x + t * long + wave * -0.25, y + wave], 1)
            cv2.polylines(photo, [(line * 8).astype(np.int32)], False, (62, 58, 60), 1, cv2.LINE_AA, 3)
            x += long + int(rng.integers(9, 17))


def bed(page: bool = True, written: int = 0, plan: int = 0, hand: bool = False, turned: float = 0, dark: bool = False, seed: int = 1) -> np.ndarray:
    """The plate as the phone sees it, turned the way a page reads: 900 x 1200, the page about 5 mm to 17 dots."""
    rng = np.random.default_rng(1)
    photo = np.full((1200, 900, 3), (112, 122, 132), np.uint8)
    photo = np.clip(photo + cv2.resize(rng.normal(0, 14, (300, 225, 3)), (900, 1200)), 0, 255).astype(np.uint8)
    for x in (215, 660):
        cv2.rectangle(photo, (x, 0), (x + 18, 360), (190, 194, 196), -1)
    cv2.rectangle(photo, (60, 332), (846, 1118), (196, 198, 198), -1)
    cv2.rectangle(photo, (60, 332), (846, 1118), (150, 152, 152), 2)
    for y in (180, 270):
        cv2.rectangle(photo, (0, y), (900, y + 20), (176, 182, 186), -1)
    cv2.rectangle(photo, (700, 150), (830, 330), (150, 96, 34), -1)
    cv2.rectangle(photo, (726, 236), (804, 392), (38, 38, 40), -1)
    if page:
        left, top, wide, tall = 156, 356, 590, 733
        layer = np.zeros_like(photo)
        sheet = photo.copy()
        cv2.rectangle(sheet, (left, top), (left + wide, top + tall), (240, 243, 243), -1)
        cv2.rectangle(layer, (left, top), (left + wide, top + tall), (255, 255, 255), -1)
        for x in range(left + 9, left + wide, 18):
            cv2.line(sheet, (x, top), (x, top + tall), (226, 210, 198), 1)
        for y in range(top + 13, top + tall, 18):
            cv2.line(sheet, (left, y), (left + wide, y), (226, 210, 198), 1)
        cv2.line(sheet, (left + wide - 70, top), (left + wide - 70, top + tall), (140, 130, 222), 1)
        _scribble(sheet, range(written), left, top, wide, seed)
        if plan:
            ink = sheet.copy()
            _scribble(ink, range(written, written + plan), left, top, wide, seed + 10)
            drawn = np.abs(ink.astype(int) - sheet).sum(2) > 60
            sheet[drawn] = (200, 90, 30)
        turn = cv2.getRotationMatrix2D((left + wide / 2, top + tall / 2), turned, 1)
        sheet, layer = (cv2.warpAffine(a, turn, (900, 1200)) for a in (sheet, layer))
        photo = np.where(layer > 127, sheet, photo)
        if not turned:
            for x in (left + 14, left + wide - 34):
                band = photo[338:1112, x:x + 24].astype(float)
                photo[338:1112, x:x + 24] = (band * 0.55 + np.array([236, 226, 214]) * 0.45).astype(np.uint8)
    if hand:
        skin = photo.copy()
        for a, b, thick in (((900, 1010), (640, 860), 130), ((640, 850), (520, 760), 44), ((630, 830), (500, 700), 44),
                            ((650, 810), (520, 650), 42), ((690, 800), (580, 640), 38)):
            cv2.line(skin, a, b, (142, 172, 214), thick, cv2.LINE_AA)
        photo = cv2.GaussianBlur(skin, (0, 0), 1.2)
    if dark:
        photo = (photo * 0.13).astype(np.uint8)
    return photo


# --- the engine

class Fake:
    def __init__(self, speed: float = 1.0):
        self.speed = speed
        self.lock = threading.RLock()
        self.heard: list[dict] = []
        self.stopped, self.enough, self.asked = threading.Event(), threading.Event(), threading.Event()
        self.shown = {
            "stage": "homed", "error": "", "said": "", "plotter": {"connected": True, "homed": True},
            "phone": {"connected": True, "locked": True, "battery": 82, "trouble": None}, "calibrated": True, "pencil": "learned",
            "lift_speed": 10, "page": None, "report": None, "job": {"state": "idle"}, "pictures": {}, "pages": None, "swap": None}
        self.images: dict[str, bytes] = {}
        self.put("live", cv2.rotate(bed(written=0), cv2.ROTATE_180))

    def put(self, name: str, photo: np.ndarray) -> None:
        data = cv2.imencode(".jpg", photo, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()
        with self.lock:
            self.images[name] = data
            if name != "live":
                self.shown["pictures"][name] = time.time()

    def state(self) -> dict:
        with self.lock:
            return copy.deepcopy(self.shown)

    def picture(self, name: str) -> bytes | None:
        return self.images.get(name)

    def set(self, **changes) -> None:
        with self.lock:
            self.shown.update(changes)

    def rest(self, seconds: float) -> None:
        self.stopped.wait(seconds / self.speed)

    # --- what the window asks for

    def do(self, ask: dict) -> None:
        action = ask.get("action", "")
        self.heard.append(ask)
        print("do", {k: v if k != "text" else f"{len(v)} characters" for k, v in ask.items()}, flush=True)
        if action == "scene":
            return self.scene(ask["name"])
        if action == "stop":
            return self.stopped.set()
        stage = self.shown["stage"]
        if action in ("continue", "finish"):
            if stage not in ("swap", "look", "starting"):
                raise real.Refused("no page is being waited for")
            return (self.asked if action == "continue" else self.enough).set()
        if action not in real.ACTIONS:
            raise real.Refused(f"unknown action {action}")
        if stage not in ("disconnected", "not_homed", "homed", "page", "planned", "finished"):
            raise real.Refused(f"busy: {stage}")
        if action == "write" and self.shown["report"] is None:
            raise real.Refused("lay the text out first")
        for event in (self.stopped, self.enough, self.asked):
            event.clear()
        self.set(error="", pages=None, stage=action)
        run = (lambda: self.write(ask.get("all") is True)) if action == "write" else lambda: self.short(action)
        threading.Thread(target=run, daemon=True).start()

    def short(self, action: str) -> None:
        self.rest(2)
        page = {"height_mm": 4.7, "free_rows": [1, 39]}
        if action == "plan":
            self.put("preview", bed(plan=22))
            return self.set(stage="planned", report={"minutes": MINUTES, "strokes": 900, "rows": [1, 39], "rest_characters": len(REST)})
        if action == "calibrate":
            self.set(calibrated=True)
        if action in ("set_pen", "test_pen"):
            self.set(pencil="set" if action == "set_pen" else "learned")
        if action in ("home", "connect"):
            self.set(plotter={"connected": True, "homed": action == "home"})
        self.set(stage="not_homed" if action == "connect" else "page" if action == "find" or self.shown["page"] else "homed",
                 page=page if action == "find" else self.shown["page"])

    def pages(self, now: int, written: int, percent: float = 100, rest: str = "") -> dict:
        left = MINUTES * (PAGES - now) + (MINUTES * (100 - percent) / 100 if written < now else 0)
        return {"now": now, "total": PAGES, "written": written, "rest_characters": round(len(REST) * (PAGES - now) / (PAGES - 1)),
                "minutes_left": round(left), "rest_text": rest}

    def write(self, everything: bool) -> None:
        self.set(report=None)
        last = PAGES if everything else 1
        for number in range(1, last + 1):
            for percent in range(0, 101, 2):
                self.set(stage="write", swap=None, job={"state": "writing", "percent": percent}, pages=self.pages(number, number - 1, percent))
                self.rest(0.5)
                if self.stopped.is_set():
                    return self.set(stage="page", job={"state": "stopped", "percent": percent})
            self.put("written", bed(written=22, seed=number))
            self.set(job={"state": "done", "percent": 100}, pages=self.pages(number, number))
            if number < last and not self.next_page(number):
                break
        if self.stopped.is_set() or not everything:
            return self.set(stage="page", swap=None)
        rest = REST[:self.shown["pages"]["rest_characters"]] if self.enough.is_set() else ""
        self.set(stage="finished", swap=None, pages={**self.shown["pages"], "rest_text": rest, "minutes_left": 0})

    def next_page(self, number: int) -> bool:
        self.asked.clear()
        rest = REST[:self.pages(number, number)["rest_characters"]]

        def see(sees: str, steady: int = 0, hint: str = "", stage: str = "swap", ready=None) -> None:
            self.set(stage=stage, swap={"sees": sees, "steady": steady, "steady_needed": 3, "ready_in": ready, "hint": hint},
                     pages=self.pages(number, number, rest=rest if stage == "swap" else ""))

        for sees, seconds in PERSON.get(number, PERSON[1]):
            for k in range(math.ceil(seconds)):
                self.put("swap", bed(page=sees != "empty", written=22 if sees in ("same", "full") else 0, hand=sees == "hand",
                                     turned=6 if sees == "crooked" else 0, dark=sees == "dark", seed=number + (30 if sees == "full" else 0)))
                see(sees, steady=min(k + 1, 3) if sees == "new" else 0, hint=REFUSED if sees == "full" else "")
                self.rest(1)
                if self.stopped.is_set() or self.enough.is_set():
                    return False
                if self.asked.is_set() and sees not in ("hand", "empty", "dark"):
                    break
            if self.asked.is_set():
                break
        see("new", 3, stage="look")
        self.rest(3)
        self.put("preview", bed(plan=22, seed=number + 1))
        for left in range(5, 0, -1):
            see("new", 3, stage="starting", ready=left)
            self.rest(1)
            if self.stopped.is_set() or self.enough.is_set():
                return False
        return True

    # --- states held for a picture

    def scene(self, name: str) -> None:
        self.__init__(self.speed)
        self.put("written", bed(written=22, seed=1))
        page, sees = {"height_mm": 4.7, "free_rows": [1, 39]}, name.partition("-")[2]
        report = {"minutes": MINUTES, "strokes": 900, "rows": [1, 39], "rest_characters": len(REST)}
        if name in ("swap-refused", "swap-blind"):       # a new page the text cannot go on; the phone unplugged meanwhile
            self.put("swap", bed())
            self.set(stage="swap", page=page, pages=self.pages(1, 1, rest=REST), swap={
                "sees": "new" if sees == "refused" else "unsure", "steady": 1 if sees == "refused" else 0, "steady_needed": 3, "ready_in": None,
                "hint": REFUSED if sees == "refused" else "the phone is not plugged in"})
        elif name.startswith("swap"):
            self.put("swap", bed(page=sees != "empty", written=22 if sees in ("same", "full") else 0, hand=sees == "hand",
                                 turned=6 if sees == "crooked" else 0, dark=sees == "dark"))
            self.set(stage="swap", page=page, pages=self.pages(1, 1, rest=REST),
                     swap={"sees": sees, "steady": 2 if sees == "new" else 0, "steady_needed": 3, "ready_in": None, "hint": REFUSED if sees == "full" else ""})
        elif name in ("look", "starting"):
            self.put("swap", bed())
            self.put("preview", bed(plan=22, seed=2))
            self.set(stage=name, page=page, pages=self.pages(1, 1),
                     swap={"sees": "new", "steady": 3, "steady_needed": 3, "ready_in": 4 if name == "starting" else None, "hint": ""})
        elif name == "write":
            self.put("live", cv2.rotate(bed(written=9, seed=2), cv2.ROTATE_180))
            self.set(stage="write", page=page, job={"state": "writing", "percent": 42}, pages=self.pages(2, 1, 42))
        elif name.startswith("finished"):
            self.set(stage="finished", page=page, job={"state": "done", "percent": 100},
                     pages={**self.pages(4, 4), "minutes_left": 0} if sees != "early" else {**self.pages(2, 2, rest=REST[:len(REST) * 2 // 3]), "total": 2})
        elif name.startswith("planned"):
            self.put("preview", bed(plan=22))
            self.set(stage="planned", page=page, report=report if sees != "one" else {**report, "rest_characters": 0})
        elif name == "trouble":
            self.set(stage="page", page=page, error="no answer to G1", job={"state": "failed", "percent": 31})
        elif name == "disconnected":
            self.set(stage="disconnected", plotter={"connected": False, "homed": False}, phone={"connected": False, "trouble": "the phone is not plugged in"})
        elif name in ("not_homed", "long-pen"):
            self.set(stage="not_homed", plotter={"connected": True, "homed": False}, long_pen=name == "long-pen")
        elif name == "calibrate":
            self.put("live", cv2.rotate(bed(page=False), cv2.ROTATE_180))
            self.set(calibrated=False, pencil="none")
        elif name == "find":
            self.set(pencil="none")
        elif name == "pencil":
            self.set(stage="page", page=page, pencil="none")
        elif name == "marks":
            self.set(stage="page", page=page, pencil="set")
        elif name == "homing":
            self.set(stage="home", plotter={"connected": True, "homed": False})
        elif name != "page":
            raise real.Refused(f"unknown scene {name}")
        else:
            self.set(stage="page", page=page)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8791)
    parser.add_argument("--speed", type=float, default=1, help="how many times faster than a person and a pencil")
    parser.add_argument("--run", action="store_true", help="begin with a text laid out, and write all of it")
    options = parser.parse_args()
    if options.port == real.PORT:
        parser.error("this port belongs to the real engine")
    fake = Fake(options.speed)
    if options.run:
        fake.set(report={"minutes": MINUTES, "rows": [1, 39], "rest_characters": len(REST)}, stage="planned")
        threading.Timer(1.5, fake.do, [{"action": "write", "all": True}]).start()
    print(f"stand-in on http://127.0.0.1:{options.port}", flush=True)
    real.serve(fake, options.port).serve_forever()


if __name__ == "__main__":
    main()
