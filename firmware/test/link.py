"""The computer's real side of the line, writemachine/legacy.py, against the built firmware in simavr: a page is streamed,
the button is held in the middle of it, and afterwards the next move must run. Run by board.sh:
link.py <board> <firmware.bin> <symbols.txt>"""
import random
import socket
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2]))
from writemachine import legacy  # noqa: E402


class Port:
    def __init__(self, sock):
        self.sock, self.rest = sock, b""
        sock.settimeout(0.2)

    def write(self, data):
        self.sock.sendall(data)

    def readline(self):
        while b"\n" not in self.rest:
            try:
                self.rest += self.sock.recv(4096)
            except TimeoutError:
                return b""
        line, self.rest = self.rest.split(b"\n", 1)
        return line + b"\n"


class Damaged(Port):
    """The same line, losing, changing and doubling characters of the page now and then."""
    chance = random.Random(3)

    def write(self, data):
        if data[:1] == b"N":
            data = b"".join({0: b"", 1: b"#", 2: bytes([b, b])}[self.chance.randrange(3)] if self.chance.random() < 0.001 else bytes([b]) for b in data)
        super().write(data)


def damaged():
    here, there = socket.socketpair()
    board = subprocess.Popen(sys.argv[1:4], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, pass_fds=[there.fileno()])
    board.stdin.write(f"run 2500\nsend G28 Z\nsend G28 X\nsend G28 Y\ntalk {there.fileno()}\nat the end\n")
    board.stdin.close()
    there.close()
    link = legacy.Link(Damaged(here), pen_up="G1 Z9.50 F600", sleep=lambda s: None)
    # Each line only says how far to go on, so that a line done twice or not at all shows in where the pen ends.
    link.stream(["G90", "G1 Z9.5 F600", "G0 X60 Y40 F6000", "G91"] + [f"G1 X{0.25 if i % 3 else 0.5} Y{0.125 * (i % 5)} F1800" for i in range(300)] + ["G90"])
    place = link.send("M114")[-1]
    here.close()
    wanted = f"X:{60 + sum(0.25 if i % 3 else 0.5 for i in range(300)):.2f} Y:{40 + sum(0.125 * (i % 5) for i in range(300)):.2f} Z:9.50"
    print(f"over a line that damages characters: {link.repeats} times asked again; {place}")
    assert link.repeats > 3 and place == wanted, wanted


def session(held_at_ms):
    here, there = socket.socketpair()
    script = f"run 2500\nsend G28 Z\nsend G28 X\nsend G28 Y\npress {held_at_ms} 2300\ntalk {there.fileno()}\nat the end\n"
    board = subprocess.Popen(sys.argv[1:4], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, pass_fds=[there.fileno()])
    board.stdin.write(script)
    board.stdin.close()
    there.close()
    link = legacy.Link(Port(here), pen_up="G1 Z9.50 F600", sleep=lambda s: None)
    page = ["G90", "G1 Z9.5 F600", "G0 X60 Y40 F6000", "G1 Z6.5 F600"]
    page += [f"G1 X{60 + i * 0.6 % 120:.2f} Y{40 + i // 200 * 8 + i % 3 * 0.4:.2f} F1800" for i in range(1200)]
    try:
        link.stream(page)
        ended = "to the end"
    except legacy.PlotterError as error:
        ended = f"{type(error).__name__}: {error}"
    counts = link.send("M71")
    link.send("M400")                                   # M114 says where the pen is at this moment: let its lift end
    before = link.send("M114")[-1]
    link.send("G1 X100 Y100 F6000")
    link.send("M400")
    after = link.send("M114")[-1]
    here.close()
    print(f"held after {held_at_ms} ms: {ended}; {counts[-1]}; {before}, then {after}; {board.stdout.read().strip().splitlines()[-1]}")
    assert ended.startswith("Stopped") and counts[-1].endswith("stop:1"), ended
    assert before.endswith("Z:9.50") and after == "X:100.00 Y:100.00 Z:9.50"


for at in (3000, 6100, 9200, 12300):
    session(at)
damaged()
