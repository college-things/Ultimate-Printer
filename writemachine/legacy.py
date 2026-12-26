"""Writing on the old SimplePlotter exactly as it stands: its own firmware, pen lifted by the Z screw.

No Klipper, no servo, no camera. It is slower and plainer than the rebuilt machine (the firmware stops at the
end of every segment, and the pen cannot land while moving), but it puts real ink on real paper today, which
is the first thing worth knowing.

The firmware (github.com/deviverr/Pen-Plotter, from 1.6 in firmware/) answers `ok` to every line: up to 1.5 when the
move has finished, from 1.6 when it is queued, so several lines are kept on the way and the moves run into each other. An `error:` line may come before the `ok`. Lines are at most 64 characters. G4 is not known to it,
so pauses are kept here, in the host.
"""
from __future__ import annotations

import re
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable, Protocol

import numpy as np

from .gcode import OutOfReach, Program
from .profile import Profile
from .strokes import Stroke, _simplify


@dataclass
class OldPlotter:
    """Limits and pen heights from the firmware's config.h. Check the two pen heights on your machine."""
    x_max: float = 234.0
    y_max: float = 191.0
    pen_up_z: float = 3.0
    pen_down_z: float = 0.5
    z_feed: float = 600.0             # mm/min, the firmware's own limit for Z
    travel_feed: float = 6000.0
    draw_feed: float = 1800.0         # mm/min; every segment starts and ends at rest, so short ones never reach it
    z_scale: float = 1.0              # real mm per commanded mm of Z. Firmware up to 1.4.0 moves Z half as far as told: 0.5
    tolerance: float = 0.04           # mm the path may be straightened by, to keep segments few and longer


    def z(self, height_mm: float) -> str:
        """The move that puts the pen at a real height, whatever the firmware thinks a millimetre is."""
        return f"G1 Z{height_mm / self.z_scale:.2f} F{self.z_feed:.0f}"

    @property
    def up(self) -> str:
        return self.z(self.pen_up_z)


# Homes one axis at a time, Z first. A bare G28 on firmware up to 1.4.0 ends by moving to 0,0 but records X as 234:
# the next move would run the carriage into the frame. One axis at a time does not do that. Nothing may move between
# the three, because each one resets the position of every axis homed so far to its switch.
HOME = ("G90", "G28 Z", "G28 X", "G28 Y")


class Placer(Protocol):
    def machine(self, page_mm: np.ndarray) -> np.ndarray: ...


def write_page(strokes: list[Stroke], placer: Placer, plotter: OldPlotter, profile: Profile, title: str = "page", seed: int = 1) -> Program:
    """A program for the old firmware. Pauses between words are written as `; pause <seconds>` for the streamer."""
    rng = np.random.default_rng(seed)
    program = Program()
    out = program.lines
    out += [f"; {title} (old firmware)", "G90", plotter.up]
    low, high = np.array([np.inf, np.inf]), np.array([-np.inf, -np.inf])
    previous_word = None
    seconds = 0.0
    for stroke in strokes:
        kept = _simplify(stroke.points, plotter.tolerance) if len(stroke.points) > 2 else np.arange(len(stroke.points))
        xy = placer.machine(stroke.points[kept])
        low, high = np.minimum(low, xy.min(axis=0)), np.maximum(high, xy.max(axis=0))
        if previous_word is not None and stroke.word != previous_word:
            pause = float(profile.word_pause_s * np.exp(rng.normal(0, profile.pause_spread)))
            out.append(f"; pause {pause:.2f}")
            seconds += pause
        previous_word = stroke.word
        out.append(f"G0 X{xy[0, 0]:.2f} Y{xy[0, 1]:.2f} F{plotter.travel_feed:.0f}")
        out.append(plotter.z(plotter.pen_down_z))
        for i in range(1, len(xy)):
            line = f"G1 X{xy[i, 0]:.2f} Y{xy[i, 1]:.2f}" + (f" F{plotter.draw_feed:.0f}" if i == 1 else "")
            out.append(line)
        out.append(plotter.up)
        # Rough time: each segment speeds up and brakes at 1000 mm/s^2, each lift is 2.5 mm at 10 mm/s.
        steps = np.linalg.norm(np.diff(xy, axis=0), axis=1)
        top = plotter.draw_feed / 60
        seconds += float(np.sum(np.where(steps < top ** 2 / 1000, 2 * np.sqrt(steps / 1000), steps / top + top / 1000))) + 0.7
        program.ink_mm += float(steps.sum())
    if len(strokes):
        if low[0] < 0 or low[1] < 0 or high[0] > plotter.x_max or high[1] > plotter.y_max:
            raise OutOfReach(f"page needs X {low[0]:.1f}..{high[0]:.1f}, Y {low[1]:.1f}..{high[1]:.1f}; "
                             f"the plotter has X 0..{plotter.x_max}, Y 0..{plotter.y_max}. Use less text or move the origin.")
        program.bounds = (float(low[0]), float(low[1]), float(high[0]), float(high[1]))
    too_long = [line for line in out if len(line) > 63]
    if too_long:
        raise ValueError(f"line too long for the firmware: {too_long[0]}")
    program.seconds = seconds
    return program


def outline(bounds: tuple[float, float, float, float], plotter: OldPlotter) -> list[str]:
    """Runs round the page's edges with the pen up, so the paper can be checked before any ink goes down."""
    x0, y0, x1, y1 = bounds
    feed = f"F{plotter.travel_feed / 2:.0f}"
    return ["G90", plotter.up, f"G0 X{x0:.2f} Y{y0:.2f} {feed}", f"G0 X{x1:.2f} Y{y0:.2f}",
            f"G0 X{x1:.2f} Y{y1:.2f}", f"G0 X{x0:.2f} Y{y1:.2f}", f"G0 X{x0:.2f} Y{y0:.2f}"]


class PlotterError(RuntimeError):
    pass


class Stopped(PlotterError):
    pass


class SimulatedPort:
    """Stands in for the plotter: answers `ok` to every line and remembers what it was sent. With it the whole
    chain can be run with nothing plugged in."""

    def __init__(self, refuse: tuple[str, ...] = (), version: str = "1.3.0"):
        self.version = version
        self.sent: list[str] = []
        self.queue: list[bytes] = []
        self.refuse = refuse

    def write(self, data: bytes) -> None:
        line = data.decode().strip()
        self.sent.append(line)
        if any(line.startswith(r) for r in self.refuse):
            self.queue.append(b"error:3 Target position out of bounds\n")
        if line == "M115":
            self.queue.append(f"FIRMWARE_NAME:SimplePlotter FIRMWARE_VERSION:{self.version} PROTOCOL_VERSION:1.0\n".encode())
        if line == "M114":
            self.queue.append(b"X:0.00 Y:0.00 Z:3.00\n")
        self.queue.append(b"ok\n")

    def readline(self) -> bytes:
        return self.queue.pop(0) if self.queue else b""


PROBE = 999_999_999      # no program is that long


def number_line(number: int, line: str) -> str:
    """`N<number> <line>*<sum>`, so that the board notices a character lost or changed on the way."""
    body, total = f"N{number} {line}", 0
    for byte in body.encode("ascii"):
        total = (total * 31 + byte) & 0xFFFF
    return f"{body}*{total}"


class Link:
    """One line out, wait for `ok`. Works on anything with write() and readline(), such as a pyserial port."""

    def __init__(self, port, pen_up: str = "G1 Z3.00 F600", sleep: Callable[[float], None] = time.sleep, reply_timeout: float = 120.0):
        self.port = port
        self.pen_up = pen_up
        self.sleep = sleep
        self.reply_timeout = reply_timeout
        self.log: list[str] = []
        self.repeats = 0                # how often a damaged line had to be sent again

    def send(self, line: str) -> list[str]:
        """Sends one command and returns what came back before its `ok`. Raises on an error reply or silence."""
        self.port.write((line + "\n").encode("ascii"))
        replies, started = [], time.monotonic()
        while True:
            raw = self.port.readline()
            if not raw:
                if time.monotonic() - started > self.reply_timeout:
                    raise PlotterError(f"no answer to: {line}")
                continue
            text = raw.decode("ascii", errors="replace").strip()
            if not text:
                continue
            self.log.append(text)
            if text == "ok":
                errors = [r for r in replies if r.startswith("error:")]
                if errors and "stopped by button" in errors[0]:
                    raise Stopped("stopped with the plotter's button")
                if errors:
                    raise PlotterError(f"{line} -> {errors[0]}")
                return replies
            replies.append(text)

    def _count_from_zero(self) -> None:
        """Number 0 begins the count anew. Alone on the line: until it is in, the board still counts for an earlier job."""
        for _ in range(20):
            self.port.write((number_line(0, "M400") + "\n").encode("ascii"))
            started = time.monotonic()
            while time.monotonic() - started < 5:
                raw = self.port.readline()
                text = raw.decode("ascii", errors="replace").strip() if raw else ""
                if text == "ok":
                    return
                if text.startswith("resend:"):
                    break
                if text.startswith("error:"):
                    raise Stopped("stopped with the plotter's button") if "stopped by button" in text else PlotterError(text)
        raise PlotterError("the line to the plotter is too bad: look at the cable and the hub")

    def version(self) -> tuple[int, int]:
        said = re.search(r"FIRMWARE_VERSION:(\d+)\.(\d+)", " ".join(self.send("M115")))
        return (int(said[1]), int(said[2])) if said else (0, 0)

    def stream(self, lines: list[str], progress: Callable[[int, int], None] | None = None,
               should_stop: Callable[[], bool] | None = None) -> int:
        """Runs a program. On any error, Ctrl-C or a stop request the pen is lifted before the error is passed on.
        Returns lines sent."""
        commands = [l for l in lines if l.strip()]
        version = self.version()
        ahead = version >= (1, 6)       # joins moves at speed and answers `ok` when a move is queued, not when it is over
        display = version >= (2, 0)     # has screens, sounds and a button of its own
        window = 6 if ahead else 1      # lines on the way at once; the board keeps 8, and its input holds 256 characters
        numbered = version >= (2, 1)    # each line carries a number and a sum, and one damaged on the way is asked for again
        if numbered:
            window = 5                  # the lines are longer
        waiting: deque[str] = deque()
        sent = 0
        first = 0                       # the number of the line that is answered next
        stuck, last = 0, -1             # how often the same line was asked for on end
        merged = False                  # two lines reached the board as one
        asked = False                   # the board was asked what it waits for; no new line goes out until it has said

        def put(number: int, line: str) -> None:
            self.port.write(((number_line(number, line) if numbered else line) + "\n").encode("ascii"))

        def heard() -> str:
            nonlocal merged
            raw = self.port.readline()
            text = raw.decode("ascii", errors="replace").strip() if raw else ""
            if text:
                self.log.append(text)
            if numbered and "Incoming line too long" in text:
                # The end of a line was lost on the way and the next one ran into it. The board did neither, though it says
                # `ok` to them once; the next line, or the question what it waits for, brings the `resend:`.
                merged = True
                return ""
            if merged and text == "ok":
                merged = False
                return ""
            if text.startswith("error:"):
                raise Stopped("stopped with the plotter's button") if "stopped by button" in text else PlotterError(f"{waiting[0] if waiting else 'nothing'} -> {text}")
            return text

        def taken() -> None:
            nonlocal first
            if not waiting:
                raise PlotterError("the plotter answers more lines than it was sent")
            waiting.popleft()
            first += 1

        def again(wanted: int) -> None:
            """The board waits for line `wanted`. What came before it gets its `ok` yet, what comes after it was not done."""
            nonlocal stuck, last, asked
            quiet = time.monotonic()
            while first < wanted or time.monotonic() - quiet < 0.3:     # the lines under way are turned down one by one
                text = heard()
                if text:
                    quiet = time.monotonic()
                if text == "ok":
                    taken()
                elif text.startswith("resend:") and text[7:].isdigit():
                    wanted = max(wanted, min(int(text[7:]), first + len(waiting)))
                elif time.monotonic() - quiet > self.reply_timeout:
                    raise PlotterError(f"no answer to: {waiting[0]}")
            asked = False
            if not waiting:
                return                  # it has them all: it was only busy
            self.repeats += 1
            stuck = stuck + 1 if first == last else 0
            last = first
            if stuck > 20:
                raise PlotterError("the line to the plotter is too bad: look at the cable and the hub")
            for offset, line in enumerate(waiting):
                put(first + offset, line)

        def answer() -> None:
            """Waits until the board is done with one line at least, or has said that it misses none."""
            nonlocal asked
            started = nudged = time.monotonic()
            before = first
            while True:
                text = heard()
                if text == "ok":
                    return taken()
                if numbered and text.startswith("resend:"):
                    if text[7:].isdigit():
                        again(min(int(text[7:]), first + len(waiting)))
                        if first > before or not waiting:
                            return
                    nudged = time.monotonic()
                    continue
                if text:
                    continue
                if numbered and time.monotonic() - nudged > (10 if asked else 2):
                    # A line may have been lost whole, or the board is only busy. A number it cannot be waiting for makes
                    # it say which one it waits for, once it has come through all that was sent before.
                    put(PROBE, "M400")
                    asked, nudged = True, time.monotonic()
                if time.monotonic() - started > self.reply_timeout:
                    raise PlotterError(f"no answer to: {waiting[0] if waiting else 'the last lines'}")
                if should_stop and should_stop():
                    raise Stopped(f"stopped after {sent} lines")

        try:
            if ahead:                   # should this computer go silent, the board lifts the pen by itself
                height = re.search(r"Z([\d.]+)", self.pen_up)
                self.send(f"M810 Z{height[1]} S4")
            if numbered:                # number 0 begins the count
                self._count_from_zero()
                first = 1
            for index, line in enumerate(commands):
                if should_stop and should_stop():
                    raise Stopped(f"stopped after {sent} lines")
                if line.startswith("; pause"):
                    while waiting or asked:
                        answer()
                    if ahead:
                        self.send("M400")
                    self.sleep(float(line.split()[2]))
                    continue
                if line.startswith(";"):
                    continue
                while len(waiting) >= window or asked:
                    answer()
                put(first + len(waiting), line)
                waiting.append(line)
                sent += 1
                if progress and index % 50 == 0:
                    progress(index, len(commands))
            while waiting or asked:
                answer()
            if ahead:
                self.send("M400")
                self.send("M810 S0")
        except BaseException:
            try:
                self._break_off(waiting, ahead)
                if display:             # after its own button the board refuses every move until it is told to go on
                    self.send("M108")
                self.send(self.pen_up)
                if ahead:
                    self.send("M810 S0")
            except Exception:
                pass
            raise
        return sent

    def _break_off(self, waiting: deque[str], ahead: bool) -> None:
        """Firmware 1.6 brakes on M410 and forgets what is queued, keeping its position. Older firmware loses its
        place on M410, so there the move it is in is left to finish."""
        if ahead:
            self.port.write(b"M410\n")
            waiting.append("M410")
        started = time.monotonic()
        while waiting and time.monotonic() - started < 10:
            if self.port.readline().strip() == b"ok":
                waiting.popleft()


def open_port(device: str, baud: int = 115200):
    """Opens the plotter's serial port. The board restarts when the port opens, so its start-up text is let go by."""
    import serial
    port = serial.Serial(device, baud, timeout=1.0)
    time.sleep(2.5)
    port.reset_input_buffer()
    return port


def find_ports() -> list[str]:
    from serial.tools import list_ports
    # The board's USB chip (FT232R, a CH340 on copies) shows up as a usbserial or wchusbserial device; headphones and the like do not.
    return [p.device for p in list_ports.comports() if "usb" in p.device.lower() or "ttyACM" in p.device or p.device.upper().startswith("COM")]
