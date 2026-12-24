import numpy as np
import pytest

from writemachine import gcode, legacy, strokes
from writemachine.profile import Profile
from writemachine.registration import FixedPlacement


FakePort = legacy.SimulatedPort


def program_for(page, origin=(100, 150)):
    return legacy.write_page(strokes.extract(page), FixedPlacement(origin=origin), legacy.OldPlotter(), Profile())


def test_program_suits_the_old_firmware(page):
    program = program_for(page)
    commands = [l for l in program.lines if not l.startswith(";")]
    assert all(len(l) <= 63 for l in commands)
    assert all(l.split()[0] in ("G0", "G1", "G90") for l in commands)       # nothing the firmware does not know
    moves = [l for l in commands if l.startswith(("G0", "G1"))]
    # The pen only moves across the paper at one of the two heights, and travels are always with the pen up.
    z = None
    for l in moves:
        words = {w[0]: float(w[1:]) for w in l.split()[1:]}
        if "Z" in words:
            z = words["Z"]
        elif l.startswith("G0"):
            assert z == 3.0
        else:
            assert z == 0.5
    assert commands[-1].startswith("G1 Z3.00")
    assert program.seconds > 0 and program.ink_mm > 0


def test_every_stroke_is_written(page):
    found = strokes.extract(page)
    program = program_for(page)
    assert sum(1 for l in program.lines if l.startswith("G1 Z0.50")) == len(found)
    drawn = np.array([[float(w[1:]) for w in l.split()[1:3]] for l in program.lines if l.startswith(("G1 X", "G0 X"))])
    placer = FixedPlacement(origin=(100, 150))
    for stroke in found:
        ends = placer.machine(stroke.points[[0, -1]])
        assert np.min(np.linalg.norm(drawn - ends[0], axis=1)) < 0.02 and np.min(np.linalg.norm(drawn - ends[1], axis=1)) < 0.02


def test_page_off_the_old_bed_is_refused(page):
    with pytest.raises(gcode.OutOfReach):
        program_for(page, origin=(200, 150))


def test_stream_sends_in_order_and_keeps_pauses_to_itself(page):
    program = program_for(page)
    port, slept = FakePort(), []
    link = legacy.Link(port, sleep=slept.append)
    sent = link.stream(program.lines)
    assert port.sent == ["M115"] + [l for l in program.lines if not l.startswith(";")]
    assert sent == len(port.sent) - 1
    assert len(slept) == sum(1 for l in program.lines if l.startswith("; pause")) > 0


def test_an_error_from_the_plotter_stops_the_job_and_lifts_the_pen():
    port = FakePort(refuse=("G1 X50",))
    link = legacy.Link(port, pen_up="G1 Z3.00 F600")
    with pytest.raises(legacy.PlotterError, match="out of bounds"):
        link.stream(["G1 Z0.50 F600", "G1 X10.00 Y10.00", "G1 X50.00 Y10.00", "G1 X60.00 Y10.00"])
    assert port.sent[-1] == "G1 Z3.00 F600" and "G1 X60.00 Y10.00" not in port.sent


def test_silence_from_the_plotter_is_an_error():
    class Dead:
        def write(self, data): pass
        def readline(self): return b""
    with pytest.raises(legacy.PlotterError, match="no answer"):
        legacy.Link(Dead(), reply_timeout=0.05).send("G28")


def test_outline_runs_with_the_pen_up():
    lines = legacy.outline((10, 20, 110, 90), legacy.OldPlotter())
    assert lines[1].startswith("G1 Z3.00") and all(l.startswith(("G90", "G1 Z", "G0")) for l in lines)


def test_a_stop_request_lifts_the_pen_and_ends_the_job():
    port = FakePort()
    link = legacy.Link(port, pen_up="G1 Z3.00 F600")
    with pytest.raises(legacy.Stopped):
        link.stream(["G1 X1.00 Y1.00", "G1 X2.00 Y2.00", "G1 X3.00 Y3.00"], should_stop=lambda: len(port.sent) >= 3)
    assert port.sent == ["M115", "G1 X1.00 Y1.00", "G1 X2.00 Y2.00", "G1 Z3.00 F600"]


class LookAhead(legacy.SimulatedPort):
    """Firmware 1.6: `ok` comes only when asked for, so what is on the way at once can be seen."""

    def __init__(self, refuse=()):
        super().__init__(refuse, version="1.6.0")
        self.most = 0

    def write(self, data):
        super().write(data)
        self.most = max(self.most, sum(1 for line in self.queue if line == b"ok\n"))


def test_new_firmware_gets_several_lines_at_once():
    port = LookAhead()
    legacy.Link(port, pen_up="G1 Z3.00 F300").stream([f"G1 X{x}.00 Y1.00" for x in range(40)])
    assert port.most == 6
    assert port.sent[:2] == ["M115", "M810 Z3.00 S4"] and port.sent[-2:] == ["M400", "M810 S0"]


def test_new_firmware_is_stopped_at_once_and_lifts_the_pen():
    port = LookAhead()
    link = legacy.Link(port, pen_up="G1 Z3.00 F300")
    with pytest.raises(legacy.Stopped):
        link.stream([f"G1 X{x}.00 Y1.00" for x in range(40)], should_stop=lambda: len(port.sent) >= 12)
    assert port.sent[-3:] == ["M410", "G1 Z3.00 F300", "M810 S0"] and len(port.sent) < 20
    assert port.queue == []


class BadLine:
    """A board with firmware 2.1 behind a line that loses, changes and doubles characters."""
    longest, merged = 64, 0

    def __init__(self, seed, odds):
        import random
        self.chance, self.odds = random.Random(seed), odds
        self.rest, self.queue, self.done, self.expected, self.late = b"", [], [], 9, 0

    def write(self, data):
        for byte in data:
            hit = self.chance.random() < self.odds and b"N" in data[:1]
            kind = self.chance.randrange(3) if hit else None
            self.rest += {None: bytes([byte]), 0: b"", 1: bytes([self.chance.randrange(33, 126)]), 2: bytes([byte, byte])}[kind]
        while b"\n" in self.rest:
            line, self.rest = self.rest.split(b"\n", 1)
            if line:
                self._take(line.decode())

    def _take(self, line):
        if len(line) > self.longest:                      # the end of a line was lost, and the next one ran into it
            self.queue.append(b"error: 7 - Incoming line too long\nok\n")
            self.merged += 1
            return
        if line.startswith("N") or "*" in line:
            body, _, total = line.rpartition("*")
            check = 0
            for byte in body.encode():
                check = (check * 31 + byte) & 0xFFFF
            number, _, rest = body[1:].partition(" ")
            if body[:1] != "N" or total != str(check) or not number.isdigit() or int(number) not in (0, self.expected):
                self.queue.append(f"resend:{self.expected}\n".encode())
                return
            self.expected, line = int(number) + 1, rest
        if line == "M115":
            self.queue.append(b"FIRMWARE_VERSION:2.1.0\nok\n")
            return
        self.done.append(line)
        self.late += 1                                    # an `ok` may come later than what is said to a line after it

    def readline(self):
        if self.queue and (not self.late or self.chance.random() < 0.5):
            first, _, more = self.queue.pop(0).partition(b"\n")
            if more:
                self.queue.insert(0, more)
            return first + b"\n"
        if self.late:
            self.late -= 1
            return b"ok\n"
        return b""


@pytest.mark.parametrize("seed", range(12))
def test_every_line_arrives_once_and_in_order_over_a_bad_line(seed, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(legacy.time, "monotonic", lambda: now.__setitem__(0, now[0] + 0.01) or now[0])
    board = BadLine(seed, 0.002)
    page = [f"G1 X{x * 1.234:.3f} Y60.244 Z5.042 F1020" for x in range(400)]
    link = legacy.Link(board, pen_up="G1 Z3.00 F300")
    link.stream(page)
    assert [line for line in board.done if line.startswith("G1")] == page
    assert link.repeats > 5


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("lost", [5, 40, 398, 399])
def test_two_lines_that_ran_into_one_are_sent_again(seed, lost, monkeypatch):
    """Seen on 24 December 2026: the page was given up at 3 %."""
    now = [0.0]
    monkeypatch.setattr(legacy.time, "monotonic", lambda: now.__setitem__(0, now[0] + 0.01) or now[0])
    board, written = BadLine(seed, 0), []
    whole = board.write

    def write(data):
        written.append(data)
        whole(data[:-1] if len(written) == lost else data)

    board.write = write
    page = [f"G1 X{x * 1.234:.3f} Y60.244 Z5.042 F1020" for x in range(400)]
    link = legacy.Link(board, pen_up="G1 Z3.00 F300")
    link.stream(page)
    assert [line for line in board.done if line.startswith("G1")] == page
    assert board.merged == 1 and link.repeats >= 1


class SlowBoard(BadLine):
    """A board that takes `slow` seconds over every line, so that a line is sent once more for fear it was lost."""

    def __init__(self, now, slow):
        super().__init__(0, 0)
        self.now, self.slow, self.inbox, self.free = now, slow, [], 0.0

    def write(self, data):
        self.inbox += data.decode().splitlines()

    def readline(self):
        self.now[0] += 0.1
        if self.inbox and self.now[0] >= self.free:
            line, done = self.inbox.pop(0), len(self.done)
            self._take(line)
            if len(self.done) > done and ("G1" in line or "M400" in line):      # turning a line down takes no time
                self.free = self.now[0] + self.slow
        return super().readline()


@pytest.mark.parametrize("slow", [0.2, 1.1, 2.3, 3.7, 6.1])
@pytest.mark.parametrize("lines", [1, 2, 5, 6, 23])
def test_slow_moves_are_not_taken_for_lost_lines(slow, lines, monkeypatch):
    """A line sent again while the board was only busy is turned down, and the last `ok` may come while that is sorted out."""
    now = [0.0]
    monkeypatch.setattr(legacy.time, "monotonic", lambda: now[0])
    board = SlowBoard(now, slow)
    page = [f"G1 X{x}.00 F900" for x in range(lines)] + ["M400"]
    legacy.Link(board, pen_up="G1 Z3.00 F300", reply_timeout=60).stream(page)
    assert [line for line in board.done if line.startswith("G1")] == page[:-1]


def test_a_hopeless_line_is_given_up(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(legacy.time, "monotonic", lambda: now.__setitem__(0, now[0] + 0.01) or now[0])
    with pytest.raises(legacy.PlotterError, match="cable"):
        legacy.Link(BadLine(1, 0.5), pen_up="G1 Z3.00 F300").stream(["G1 X1 Y1"] * 50)
