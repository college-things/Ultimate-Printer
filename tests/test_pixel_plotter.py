"""The plotter's part of the phone app, run on this computer, between the Mac's side and a made-up board."""
import http.client
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path

import pytest

from test_wireless import PAGE, RUN, Numbered, ended
from writemachine import carry_on, daemon, wireless
from writemachine.eyes import EyeError

APP = Path(__file__).parent.parent / "apps" / "eye-android"
STUDIO = Path("/Applications/Android Studio.app/Contents/jbr/Contents/Home")


@pytest.fixture(scope="session")
def program():
    if not (APP / "local.properties").exists():
        pytest.skip("needs the Android tools: see apps/eye-android")
    java = os.environ.get("JAVA_HOME") or (str(STUDIO) if STUDIO.exists() else "")
    if not java and not shutil.which("java"):
        pytest.skip("needs Java")
    around = {**os.environ, **({"JAVA_HOME": java} if java else {})}
    subprocess.run(["./gradlew", "-q", ":bench:installDist"], cwd=APP, env=around, check=True)
    return APP / "bench" / "build" / "install" / "bench" / "bin" / "bench", around


class Way:
    """Stands for eyes.PixelEye: how to get to the app."""
    def __init__(self, port):
        self.there, self.port, self.away, self.started = port, 0, False, 0

    def _connect(self, timeout):
        if self.away:
            raise EyeError("Pixel: the phone is not plugged in")
        return http.client.HTTPConnection("127.0.0.1", self.there, timeout=timeout)

    def _start(self):
        self.started += 1


@pytest.fixture
def phone(program, tmp_path, monkeypatch):
    monkeypatch.setattr(daemon, "SOCKET", tmp_path / "p.sock")
    monkeypatch.setattr(carry_on, "keep", lambda lines: (tmp_path / "unfinished.json").write_text("{}"))
    running = []

    def begin(**board):
        with socket.create_server(("127.0.0.1", 0)) as door, socket.create_server(("127.0.0.1", 0)) as free:
            port = free.getsockname()[1]
            free.close()
            running.append(subprocess.Popen([program[0], str(port), str(door.getsockname()[1])], env=program[1]))
            door.settimeout(20)
            line, _ = door.accept()
        plotter = Numbered(line, **board)
        plotter.start()
        remote = wireless.PixelPlotter(Way(port))
        for _ in range(100):
            try:
                remote._ask({"do": "status"})
                break
            except OSError:
                time.sleep(0.05)
        remote.board = plotter
        return remote

    yield begin
    for process in running:
        process.kill()


@pytest.mark.parametrize("damage", [0.0, 0.03])
def test_a_page_arrives_whole_and_in_order(phone, damage):
    remote = phone(damage=damage)
    assert remote.handle(RUN) == {"started": True}
    job = ended(remote)
    assert job["state"] == "done" and job["percent"] == 100 and (job["repeats"] > 0) == (damage > 0)
    done = remote.board.done
    assert done[done.index("G90"):-2] == [line for line in PAGE if line[0] != ";"]
    assert done[-2:] == ["M400", "M810 S0"] and "M810 Z9.50 S4" in done


def test_stop_from_the_mac_and_from_the_screen(phone, tmp_path):
    remote = phone(pace=0.01)
    for tap in (False, True):
        remote.handle(RUN)
        assert (tmp_path / "unfinished.json").exists()
        with pytest.raises(RuntimeError, match="a job is running"):
            remote.handle({"do": "send", "lines": ["M503"]})
        time.sleep(0.3)
        if tap:
            line = remote.eye._connect(5)
            line.request("POST", "/halt")
            line.getresponse()
        else:
            assert remote.handle({"do": "stop"}) == {"stopping": True}
        assert ended(remote)["state"] == "stopped" and not (tmp_path / "unfinished.json").exists()
        assert remote.board.done[-5:] == ["M410", "M108", "G90", "G1 Z9.50 F600", "M810 S0"]
    remote.board.pace = 0
    remote.handle(RUN)
    assert ended(remote)["state"] == "done"


def test_the_page_goes_on_without_the_mac(phone):
    remote = phone(pace=0.004)
    remote.handle(RUN)
    remote.eye.away = True
    assert remote.handle({"do": "status"})["job"]["state"] == "writing"
    with pytest.raises(RuntimeError, match="its own button"):
        remote.handle({"do": "stop"})
    time.sleep(1)
    remote.eye.away = False
    assert ended(remote)["state"] == "done"
    remote.eye.away = True                                # the daemon lives on: the board has not lost its place
    with pytest.raises(RuntimeError, match="no way to the plotter"):
        remote.handle({"do": "status"})
    remote.eye.away = False
    assert remote.handle({"do": "status"})["job"]["state"] == "done"


def test_a_pulled_cable_ends_the_page_and_it_can_be_carried_on(phone, tmp_path):
    remote = phone(pace=0.01)
    remote.handle(RUN)
    time.sleep(0.3)
    remote.board.sock.shutdown(socket.SHUT_RDWR)
    job = ended(remote)
    assert job["state"] == "failed" and "cable" in job["error"] and (tmp_path / "unfinished.json").exists()
    with pytest.raises(RuntimeError, match="not plugged into the phone"):
        remote.handle({"do": "send", "lines": ["M503"]})


def test_bad_requests_leave_the_board_free(phone):
    remote = phone()
    for bad in ({"do": "run", "lines": ["G90"]}, {"do": "run", "lines": [], "pen_up": "G1 Z9"}, {"do": "dance"}):
        with pytest.raises(RuntimeError):
            remote._ask(bad)
    assert re.search("2.1", remote.handle({"do": "send", "lines": ["M115"]})["replies"][0][0])
