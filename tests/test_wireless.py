"""The ESP8266's own code (firmware/wifi/src), built for this computer, between the Mac's side and a made-up board."""
import random
import re
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest

from test_engine import desk  # noqa: F401
from test_pages import NEW, start, table, until  # noqa: F401
from test_station import board  # noqa: F401
from writemachine import carry_on, daemon, legacy, station, wireless

SOURCE = Path(__file__).parent.parent / "firmware" / "wifi"
JSON = SOURCE / ".pio" / "libdeps" / "esp8266" / "ArduinoJson" / "src"
KEY = "0123456789abcdef"


class Numbered(threading.Thread):
    """A board of firmware 2.1: does numbered lines in turn and asks again for one that is missing or damaged."""

    def __init__(self, sock, damage=0.0, pace=0.0):
        super().__init__(daemon=True)
        self.sock, self.damage, self.pace, self.done, self.wanted = sock, damage, pace, [], 0
        self.chance = random.Random(5)

    def say(self, text):
        self.sock.sendall((text + "\n").encode())

    def run(self):
        for raw in self.sock.makefile("rb"):
            line = raw.decode("ascii", "replace").strip()
            if line.startswith("N") and self.chance.random() < self.damage:
                line = line[:4] + "#" + line[5:]
            found = re.fullmatch(r"N(\d+) (.*)\*(\d+)", line)
            if line.startswith("N"):
                if not found or legacy.number_line(int(found[1]), found[2]) != line or int(found[1]) not in (0, self.wanted):
                    self.say(f"resend:{self.wanted}")
                    continue
                self.wanted, line = int(found[1]) + 1, found[2]
                time.sleep(self.pace)
            if line == "M115":
                self.say("FIRMWARE_NAME:SimplePlotter FIRMWARE_VERSION:2.1.0")
            self.done.append(line)
            self.say("ok")


@pytest.fixture(scope="session")
def program(tmp_path_factory):
    if not JSON.exists() or not shutil.which("c++"):
        pytest.skip("needs a compiler and `pio run` in firmware/wifi")
    built = tmp_path_factory.mktemp("esp") / "host"
    subprocess.run(["c++", "-std=c++17", "-O1", "-fsanitize=address,undefined", "-pthread", f"-I{JSON}", str(SOURCE / "test" / "host.cpp"), "-o", str(built)], check=True)
    return built


@pytest.fixture
def esp(program, tmp_path, monkeypatch):
    monkeypatch.setattr(daemon, "SOCKET", tmp_path / "p.sock")
    monkeypatch.setattr(carry_on, "keep", lambda lines: (tmp_path / "unfinished.json").write_text("{}"))
    running = []

    def begin(**board):
        here, there = socket.socketpair()
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        process = subprocess.Popen([program, str(port), str(there.fileno()), str(tmp_path / "page")], pass_fds=[there.fileno()], stdout=subprocess.PIPE, text=True)
        there.close()
        running.append(process)
        plotter = Numbered(here, **board)
        plotter.start()
        remote = wireless.WirelessPlotter("127.0.0.1", KEY, port)
        remote._ask({"do": "status"}, tries=20)
        remote.process, remote.board = process, plotter
        return remote

    yield begin
    for process in running:
        process.kill()


def ended(remote, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        job = remote.handle({"do": "status"})["job"]
        if job["state"] != "writing":
            return job
        time.sleep(0.05)
    raise AssertionError("still writing")


PAGE = ["G90", "M73 P0"] + [f"G1 X{i / 10:.2f} Y20.00 F1800" for i in range(400)] + ["; the end", "G1 Z9 F600"]
RUN = {"do": "run", "lines": PAGE, "pen_up": "G1 Z9.50 F600"}


@pytest.mark.parametrize("damage", [0.0, 0.03])
def test_a_page_arrives_whole_and_in_order(esp, damage):
    remote = esp(damage=damage)
    assert remote.handle(RUN) == {"started": True}
    job = ended(remote)
    assert job["state"] == "done" and job["percent"] == 100 and "started" in job
    assert (job["repeats"] > 0) == (damage > 0)
    done = remote.board.done
    assert done[done.index("G90"):-2] == [line for line in PAGE if line[0] != ";"]
    assert done[-2:] == ["M400", "M810 S0"] and "M810 Z9.50 S4" in done


def test_a_stop_lifts_the_pen_and_the_next_page_can_be_written(esp, tmp_path):
    remote = esp(pace=0.01)
    remote.handle(RUN)
    assert (tmp_path / "unfinished.json").exists()
    with pytest.raises(RuntimeError, match="a job is running"):
        remote.handle({"do": "send", "lines": ["M503"]})
    time.sleep(0.3)
    assert remote.handle({"do": "stop"}) == {"stopping": True}
    assert ended(remote)["state"] == "stopped" and not (tmp_path / "unfinished.json").exists()
    assert remote.board.done[-5:] == ["M410", "M108", "G90", "G1 Z9.50 F600", "M810 S0"]
    remote.board.pace = 0
    remote.handle(RUN)
    assert ended(remote)["state"] == "done"


def test_the_page_goes_on_without_wifi(esp):
    remote = esp(pace=0.004)
    remote.handle(RUN)
    there, remote.address = remote.address, ("127.0.0.1", 1)
    state = remote.handle({"do": "status"})
    assert state["job"]["state"] == "writing" and state["signal"] is None
    with pytest.raises(RuntimeError, match="its own button"):
        remote.handle({"do": "stop"})
    time.sleep(1)
    remote.address = there
    assert ended(remote)["state"] == "done"
    remote.address = ("127.0.0.1", 1)
    with pytest.raises(OSError):                          # with nothing to wait for, the daemon ends and can be started anew
        remote.handle({"do": "status"})


def test_an_esp_that_started_anew_is_noticed(esp):
    remote = esp()
    remote.job, remote.page = {"state": "writing", "started": 1}, True
    job = remote.handle({"do": "status"})["job"]
    assert job["state"] == "failed" and "broke off" in job["error"]


def test_strangers_and_half_programs_are_refused(esp):
    remote = esp()
    with pytest.raises(RuntimeError, match="arrive whole"):
        remote._ask({"do": "run", "pen_up": "G1 Z9", "bytes": 4, "lines": 1, "sum": 1}, b"G90\n")
    for wrong in ("", "0123456789abcdeX", KEY + "0"):
        remote.key = wrong
        with pytest.raises(RuntimeError, match="key is wrong"):
            remote.handle({"do": "send", "lines": ["G28 Z"]})
    remote.key = KEY
    assert remote.handle({"do": "send", "lines": ["M115"]})["replies"][0][0].startswith("FIRMWARE")
    assert "G28 Z" not in remote.board.done and "G90" not in remote.board.done


def test_the_daemon_passes_requests_on(esp, tmp_path):
    import tempfile
    remote = esp()
    with tempfile.TemporaryDirectory(dir="/tmp") as short:
        path = Path(short) / "p.sock"
        server = daemon.serve(remote, path)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        daemon.SOCKET = path                              # the fixture puts it back
        link = daemon.DaemonLink("G1 Z9.50 F600", sleep=lambda s: time.sleep(0.02))
        assert link.stream(PAGE) == len(PAGE)
        assert not station.turns_pages()
        with pytest.raises(legacy.PlotterError, match="not been set up"):
            station.turn_page()
        daemon.ask({"do": "turner", "set": {"ready": True, "roll_s": 0.1, "sweep_s": 0.5}})
        assert station.turns_pages()
        station.turn_page(1)
        server.shutdown()
        server.server_close()
    remote.process.kill()
    said = [line.split() for line in remote.process.stdout.read().splitlines()]
    order = [name for i, (name, _) in enumerate(said) if i == 0 or said[i - 1][0] != name]
    assert order == ["press", "sweep", "press", "roll", "press", "roll", "sweep", "press", "sweep", "press", "rest"]
    # The first try stays far from the hardest press (45); touching is 60, clear of the paper 90.
    assert 50 < min(float(value) for name, value in said if name == "press") < 60


def test_wrong_numbers_for_the_turner_are_refused(esp):
    remote = esp()
    for wrong in ({"left": 200}, {"speed": 2}, {"roll_s": 60}, {"sweep_s": 0}):
        with pytest.raises(RuntimeError, match="outside"):
            remote.handle({"do": "turner", "set": wrong})
    assert remote.handle({"do": "turner"})["setup"]["left"] == 175


def test_the_turner_changes_the_page_and_the_run_goes_on(table, monkeypatch):  # noqa: F811
    tries = []

    def turn(attempt):
        tries.append(attempt)
        if len(tries) != 1:                               # the first time the leaf slips off
            table.lies = NEW

    monkeypatch.setattr(station, "turns_pages", lambda: True)
    monkeypatch.setattr(station, "turn_page", turn)
    start(table, all=True)
    until(table, "write")
    until(table, "look", "starting")
    assert tries == [1, 2]


def test_a_person_is_called_when_the_leaf_does_not_come(table, monkeypatch):  # noqa: F811
    tries = []
    monkeypatch.setattr(station, "turns_pages", lambda: True)
    monkeypatch.setattr(station, "turn_page", tries.append)
    start(table, all=True)
    end = time.monotonic() + 10
    while time.monotonic() < end and "by hand" not in ((table.state()["swap"] or {}).get("hint") or ""):
        time.sleep(0.005)
    assert tries == [1, 2, 3]
    table.lies = NEW
    until(table, "write")
