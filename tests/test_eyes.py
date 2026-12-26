"""The two camera apps, played by a small HTTP server here. No phone, no iPad, no adb."""
import json
import plistlib
import socket
import struct
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from writemachine import eyes

JPEG = b"\xff\xd8 a photo \xff\xd9"


class App(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def _say(self, code, body, kind="application/json", **headers):
        self.send_response(code)
        for name, value in {"Content-Type": kind, "Content-Length": len(body), **headers}.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(body)

    def _status(self):
        s = self.server
        return {"camera_ready": s.front, "in_front": s.front, "trouble": None, "focus_locked": s.locked, "stop_pressed": s.stops}

    def do_GET(self):
        s = self.server
        s.asked.append(self.path)
        if self.path == "/status":
            self._say(200, json.dumps(self._status()).encode())
        elif not s.front:
            self._say(503, json.dumps({"error": "the app is not in front", "in_front": False}).encode())
        elif s.trouble:
            self._say(503, json.dumps({"error": s.trouble, "in_front": True}).encode())
        elif self.path == "/still.jpg":
            self._say(200, s.photo, "image/jpeg", X_Lens_Position=3.5, X_Exposure_Ms=20.0, X_Iso=100, X_Zoom=1.0,
                      X_Focus_Locked=str(s.locked).lower())
        elif self.path == "/preview.mjpg":
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.end_headers()
            for i in range(s.frames):
                frame = b"\xff\xd8\r\n\r\n%d\xff\xd9" % i           # blank lines inside a frame must not end it
                self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(frame) + frame + b"\r\n")

    def do_POST(self):
        self.server.asked.append(self.path)
        self.server.locked = self.path == "/lock"
        self._say(200, json.dumps(self._status()).encode())


@pytest.fixture
def app():
    server = ThreadingHTTPServer(("127.0.0.1", 0), App)
    server.front, server.locked, server.stops, server.frames, server.trouble = True, False, 0, 3, None
    server.photo, server.asked = JPEG, []
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


class Phone:
    """Stands in for adb: answers as the phone would and notes what it was told."""

    def __init__(self, app):
        self.app, self.ran, self.fault = app, [], ""
        self.forwards, self.awake, self.keyguard = "", True, False

    def __call__(self, command, **_):
        line = " ".join(command[1:])
        self.ran.append(line)
        if self.fault:
            return subprocess.CompletedProcess(command, 1, "", self.fault)
        out = ""
        if line == "get-serialno":
            out = "PHONE\n"
        elif line == "forward --list":
            out = self.forwards + "\n"
        elif line.startswith("forward tcp:0"):
            out = f"{self.app.server_port}\n"
        elif "dumpsys power" in line:
            out = "  mWakefulness=" + ("Awake" if self.awake else "Asleep")
        elif "dumpsys window" in line:
            out = f"    isKeyguardShowing={str(self.keyguard).lower()}"
        elif "am start" in line:
            self.app.front = True
        return subprocess.CompletedProcess(command, 0, out, "")


@pytest.fixture
def phone(app, monkeypatch):
    phone = Phone(app)
    monkeypatch.setattr(eyes, "_adb", lambda: "adb")
    monkeypatch.setattr(eyes.subprocess, "run", phone)
    monkeypatch.setattr(eyes.time, "sleep", lambda _: None)
    return phone


def test_status_lock_and_unlock(phone, app):
    eye = eyes.PixelEye()
    app.stops = 2
    assert eye.status()["stop_pressed"] == 2
    assert eye.lock()["focus_locked"] is True
    assert eye.unlock()["focus_locked"] is False


def test_still_is_written_and_tells_the_lens(phone, app, tmp_path):
    eye = eyes.PixelEye()
    said = eye.still(tmp_path / "new" / "a.jpg")
    assert (tmp_path / "new" / "a.jpg").read_bytes() == JPEG
    assert said == {"lens_position": 3.5, "exposure_ms": 20.0, "iso": 100.0, "zoom": 1.0, "focus_locked": False}


def test_the_lamp_has_its_own_requests(phone, app):
    eye = eyes.PixelEye()
    eye.torch(True), eye.torch(False)
    assert app.asked[-2:] == ["/torch/on", "/torch/off"]


def test_snapshot_is_what_the_old_camera_gave(phone, app, tmp_path):
    assert eyes.PixelEye().snapshot(str(tmp_path / "b.jpg")) == tmp_path / "b.jpg"


def test_a_cut_photo_is_refused_and_not_written(phone, app, tmp_path):
    app.photo = JPEG[:-2]
    with pytest.raises(eyes.EyeError, match="not a whole JPEG"):
        eyes.PixelEye().still(tmp_path / "c.jpg")
    assert not (tmp_path / "c.jpg").exists()


def test_preview_frames(phone, app):
    eye = eyes.PixelEye()
    assert [f[6:-2] for f in eye.preview()] == [b"0", b"1", b"2"]
    assert eye.preview_frame()[6:-2] == b"0"
    app.frames = 0
    with pytest.raises(eyes.EyeError, match="before its first frame"):
        eye.preview_frame()


def test_a_forward_left_by_an_earlier_run_is_used_again(phone, app):
    phone.forwards = f"OTHER tcp:1 tcp:8765\nPHONE tcp:2 tcp:99\nPHONE tcp:{app.server_port} tcp:8765\n"
    eyes.PixelEye().status()
    assert not any(line.startswith("forward tcp:0") for line in phone.ran)


def test_the_app_is_started_only_when_it_is_not_in_front(phone, app, tmp_path):
    eye = eyes.PixelEye()
    eye.still(tmp_path / "d.jpg")
    assert not any("am start" in line for line in phone.ran)
    app.front = False
    eye.still(tmp_path / "d.jpg")
    assert sum("am start" in line for line in phone.ran) == 1


def test_trouble_in_the_app_is_passed_on_without_a_restart(phone, app, tmp_path):
    app.trouble = "the lens did not come to rest"
    with pytest.raises(eyes.EyeError, match="Pixel: the lens did not come to rest"):
        eyes.PixelEye().still(tmp_path / "e.jpg")
    assert not any("am start" in line for line in phone.ran)


@pytest.mark.parametrize("fault, says", [
    ("error: no devices/emulators found", "not plugged in"),
    ("error: device unauthorized.", "tap Allow USB debugging"),
    ("error: more than one device/emulator", "several"),
])
def test_adb_faults_are_told_plainly(phone, app, fault, says):
    phone.fault = fault
    with pytest.raises(eyes.PhoneError, match=says):              # what catches the old camera's errors catches these
        eyes.PixelEye().status()


class Air(Phone):
    """The phone on a charger: adb knows it only over Wi-Fi, or also by cable."""
    there = ()

    def __call__(self, command, **rest):
        line = " ".join(command[1:])
        if line == "devices":
            return subprocess.CompletedProcess(command, 0, "List of devices attached\n" + "".join(f"{n}\tdevice\n" for n in self.there), "")
        if line == "mdns services":
            return subprocess.CompletedProcess(command, 0, "List of discovered mdns services\nadb-X _adb-tls-connect._tcp 10.0.0.5:4000\n", "")
        if line.startswith("connect"):
            self.there = (line.split()[1],)
        if command[1] == "-s" and command[2] in self.there:
            return super().__call__([command[0], *command[3:]], **rest)
        if line.startswith("connect"):
            return subprocess.CompletedProcess(command, 0, "", "")
        fault = "adb: device not found" if command[1] == "-s" else "error: more than one device/emulator" if self.there else "error: no devices/emulators found"
        return subprocess.CompletedProcess(command, 1, "", fault)


def test_a_phone_on_the_charger_is_found_over_wifi_and_the_cable_comes_first(app, monkeypatch):
    phone = Air(app)
    monkeypatch.setattr(eyes, "_adb", lambda: "adb")
    monkeypatch.setattr(eyes.subprocess, "run", phone)
    eye = eyes.PixelEye()
    eye.status()
    assert eye.serial == "10.0.0.5:4000"
    phone.there = ("10.0.0.5:4000", "CABLE")
    fresh = eyes.PixelEye()
    fresh.status()
    assert fresh.serial == "CABLE"
    phone.there, eye.port = ("CABLE",), 0                         # it left the Wi-Fi
    eye.status()
    phone.there = ("ONE", "TWO")
    with pytest.raises(eyes.EyeError, match="several"):
        eyes.PixelEye().status()


def test_an_emulator_is_never_taken_for_the_phone(app, monkeypatch):
    phone = Air(app)
    monkeypatch.setattr(eyes, "_adb", lambda: "adb")
    monkeypatch.setattr(eyes.subprocess, "run", phone)
    phone.there = ("emulator-5554", "CABLE")
    eye = eyes.PixelEye()
    eye.status()
    assert eye.serial == "CABLE"
    monkeypatch.setattr(eyes.subprocess, "run", lambda command, **_: subprocess.CompletedProcess(
        command, 0, "" if command[1] == "mdns" else "List of devices attached\nemulator-5554\tdevice\n", ""))
    with pytest.raises(eyes.EyeError, match="not plugged in"):
        eyes.PixelEye().status()


def test_a_frozen_app_is_brought_back(phone, app, monkeypatch):
    eye, real, first = eyes.PixelEye(), eyes.http.client.HTTPConnection.getresponse, iter([True])

    def answer(connection):
        if next(first, False):
            raise TimeoutError
        return real(connection)

    monkeypatch.setattr(eyes.http.client.HTTPConnection, "getresponse", answer)
    assert eye.status()["in_front"] and sum("am start" in line for line in phone.ran) == 1


def test_a_locked_phone_is_woken_but_not_forced(phone, app, tmp_path):
    app.front, phone.awake, phone.keyguard = False, False, True
    with pytest.raises(eyes.EyeError, match="locked: unlock it"):
        eyes.PixelEye().still(tmp_path / "f.jpg")
    assert any("KEYCODE_WAKEUP" in line for line in phone.ran)
    assert not any("am start" in line for line in phone.ran)


# ---- the iPad

class Usbmuxd:
    """macOS's USB service: lists devices, and turns a connection into a pipe to a port on one of them."""

    def __init__(self, path, app):
        self.app, self.listening, self.asked = app, True, []
        self.devices = [self.device(1, "PHONE-1", 0x12A8), self.device(2, "IPAD-1", 0x12AB), self.device(3, "IPAD-1", 0x12AB, "Network")]
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.bind(str(path))
        self.socket.listen()
        threading.Thread(target=self._run, daemon=True).start()

    @staticmethod
    def device(number, serial, product, way="USB"):
        return {"DeviceID": number, "Properties": {"DeviceID": number, "SerialNumber": serial, "ProductID": product, "ConnectionType": way}}

    def _run(self):
        while True:
            try:
                line, _ = self.socket.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(line,), daemon=True).start()

    def _serve(self, line):
        with line:
            length, version, kind, tag = struct.unpack("<4I", line.recv(16, socket.MSG_WAITALL))
            message = plistlib.loads(line.recv(length - 16, socket.MSG_WAITALL))
            assert (version, kind) == (1, 8)
            self.asked.append(message)
            if message["MessageType"] == "ListDevices":
                return self._answer(line, tag, {"DeviceList": self.devices})
            if not self.listening:
                return self._answer(line, tag, {"MessageType": "Result", "Number": 3})
            self._answer(line, tag, {"MessageType": "Result", "Number": 0})
            with socket.create_connection(("127.0.0.1", self.app.server_port)) as far:
                back = threading.Thread(target=self._pipe, args=(far, line), daemon=True)
                back.start()
                self._pipe(line, far)
                back.join(2)

    @staticmethod
    def _answer(line, tag, body):
        body = plistlib.dumps(body)
        packet = struct.pack("<4I", 16 + len(body), 1, 8, tag) + body
        line.sendall(packet[:9])                                  # in two pieces, as a real socket may
        line.sendall(packet[9:])

    @staticmethod
    def _pipe(a, b):
        try:
            while data := a.recv(65536):
                b.sendall(data)
            b.shutdown(socket.SHUT_WR)
        except OSError:
            pass


@pytest.fixture
def mux(app):
    with tempfile.TemporaryDirectory(dir="/tmp") as short:              # a socket's path may not be long
        mux = Usbmuxd(Path(short) / "mux", app)
        mux.path = str(Path(short) / "mux")
        yield mux
        mux.socket.close()


def test_the_ipad_is_reached_through_the_cable(mux, app, tmp_path):
    eye = eyes.IPadEye(usbmuxd=mux.path)
    assert eye.status()["camera_ready"] is True
    call = mux.asked[-1]
    assert call["DeviceID"] == 2                                        # not the iPhone, not the iPad over Wi-Fi
    assert call["PortNumber"] == socket.htons(8765)
    eye.snapshot(tmp_path / "side.jpg")
    assert (tmp_path / "side.jpg").read_bytes() == JPEG
    assert eye.lock()["focus_locked"] is True
    assert len(list(eye.preview())) == 3


def test_an_absent_ipad(mux):
    mux.devices = mux.devices[:1]
    with pytest.raises(eyes.EyeError, match="not plugged in"):
        eyes.IPadEye(usbmuxd=mux.path).status()


def test_two_ipads_need_an_id(mux):
    mux.devices.append(mux.device(4, "IPAD-2", 0x12AB))
    with pytest.raises(eyes.EyeError, match="several"):
        eyes.IPadEye(usbmuxd=mux.path).status()
    eyes.IPadEye("IPAD2", usbmuxd=mux.path).status()                    # with or without the dash
    assert mux.asked[-1]["DeviceID"] == 4


def test_no_usb_service(tmp_path):
    with pytest.raises(eyes.EyeError, match="USB service"):
        eyes.IPadEye(usbmuxd=str(tmp_path / "none")).status()


def launches(monkeypatch, code, says="", then=lambda: None):
    ran = []

    def run(command, **_):
        ran.append(command)
        then()
        return subprocess.CompletedProcess(command, code, "", says)
    monkeypatch.setattr(eyes.subprocess, "run", run)
    monkeypatch.setattr(eyes.time, "sleep", lambda _: None)
    return ran


def test_a_closed_ipad_app_is_started_once(mux, monkeypatch):
    mux.listening = False
    ran = launches(monkeypatch, 0, then=lambda: setattr(mux, "listening", True))
    assert eyes.IPadEye(usbmuxd=mux.path).status()["camera_ready"] is True
    assert len(ran) == 1 and ran[0][-2:] == ["IPAD-1", eyes.APP]


@pytest.mark.parametrize("says, means", [
    ("ERROR: Unable to launch dev.x because the device was not, or could not be, unlocked. (Locked)", "it is locked"),
    ("ERROR: The requested application dev.x is not installed.", "not installed"),
    ("ERROR: something else", "did not start: ERROR: something else"),
])
def test_why_the_ipad_app_did_not_start(mux, monkeypatch, says, means):
    mux.listening = False
    launches(monkeypatch, 1, says)
    with pytest.raises(eyes.EyeError, match=means):
        eyes.IPadEye(usbmuxd=mux.path).status()


def test_a_phone_that_got_another_address_is_found_again(app, monkeypatch):
    """The old address stays in adb's list as offline, and the first look at the network finds nothing."""
    phone, asked = Air(app), []

    def run(command, **rest):
        line = " ".join(command[1:])
        asked.append(line)
        if line == "devices" and not phone.there:
            return subprocess.CompletedProcess(command, 0, "List of devices attached\n10.0.0.4:4000\toffline\n", "")
        if line == "mdns services" and asked.count(line) == 1:
            return subprocess.CompletedProcess(command, 0, "List of discovered mdns services\n", "")
        return phone(command, **rest)

    monkeypatch.setattr(eyes, "_adb", lambda: "adb")
    monkeypatch.setattr(eyes.subprocess, "run", run)
    monkeypatch.setattr(eyes.time, "sleep", lambda _: None)
    eye = eyes.PixelEye()
    eye.status()
    assert eye.serial == "10.0.0.5:4000" and "disconnect 10.0.0.4:4000" in asked
