"""The cameras on the plotter: our own small app on the Pixel above the bed, and the same on an iPad at the side.

Both apps answer plain HTTP on their own 127.0.0.1:8765, so the only way in from here is the USB cable: adb carries it
for the Pixel, macOS's usbmuxd for the iPad. The Mac side of STOP is `status()["stop_pressed"]`: it only ever grows,
so remember the number before a job and stop when it changes.
"""
from __future__ import annotations

import http.client
import json
import plistlib
import re
import socket
import struct
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

from .phone import PhoneError, _adb

PORT = 8765
APP = "dev.ultimateprinter.eye"
USBMUXD = "/var/run/usbmuxd"
IPAD = 0x12AB                                         # Apple's USB product number, the same for every iPad


class EyeError(PhoneError):
    pass


class Eye:
    """What both cameras can do. How to reach the app, and how to start it, is up to the two classes below."""

    name = "camera"

    def _connect(self, timeout: float) -> http.client.HTTPConnection:
        raise NotImplementedError

    def _start(self) -> None:
        """Brings the app to the front, or says what a person has to do first."""
        raise NotImplementedError

    def _await_app(self) -> None:
        """After a start: first the process has to come up, then the camera. The request that follows says what failed."""
        for _ in range(20):
            time.sleep(0.25)
            try:
                connection = self._connect(2)
                connection.request("GET", "/status")
                now = json.loads(connection.getresponse().read())
            except (OSError, http.client.HTTPException, ValueError):
                continue
            if now["camera_ready"] or now["trouble"]:
                return

    def _open(self, method: str, path: str, timeout: float) -> http.client.HTTPResponse:
        """One request. If the app is not there or not in front it is started once, so the usual call costs no check."""
        for attempt in (1, 2):
            started = attempt == 2
            try:
                connection = self._connect(timeout)
                connection.request(method, path)
                answer = connection.getresponse()
            except TimeoutError as e:                 # another app is in front: Android freezes ours, its port stays open
                if started:
                    raise EyeError(f"{self.name}: the app did not answer {path} in {timeout:.0f} s") from e
                self._start()
                continue
            except (OSError, http.client.HTTPException) as e:      # refused, or adb hung up: nobody listens there
                if started:
                    raise EyeError(f"{self.name}: the app is not running ({e or type(e).__name__})") from e
                self._start()
                continue
            if answer.status == 200:
                return answer
            body = answer.read()
            try:
                said = json.loads(body)
            except ValueError:
                said = {}
            if said.get("in_front") is False and not started:
                self._start()
                continue
            raise EyeError(f"{self.name}: {said.get('error') or f'answer {answer.status}'}")
        raise AssertionError("unreachable")

    def _json(self, method: str, path: str, timeout: float) -> dict:
        with self._open(method, path, timeout) as answer:
            return json.loads(answer.read())

    def status(self) -> dict:
        return self._json("GET", "/status", 5)

    def lock(self) -> dict:
        """Focuses, sets light and colour once, and holds them until `unlock` or until the app is started anew."""
        return self._json("POST", "/lock", 25)

    def relight(self) -> dict:
        """Sets light and colour once more and leaves the focus, which gives the picture its scale. Only the Pixel can."""
        return self._json("POST", "/relight", 25)

    def torch(self, on: bool) -> dict:
        """The phone's lamp, with the light measured anew for it. It goes out by itself when no photo is asked for in
        30 s. Only the Pixel has one."""
        return self._json("POST", "/torch/on" if on else "/torch/off", 25)

    def unlock(self) -> dict:
        return self._json("POST", "/unlock", 15)

    def still(self, path: str | Path) -> dict:
        """One full-size photo into a file. Returns what the lens and the exposure were for that very photo."""
        try:
            with self._open("GET", "/still.jpg", 25) as answer:
                photo, headers = answer.read(), answer.headers
        except (OSError, http.client.HTTPException) as e:
            raise EyeError(f"{self.name}: the photo broke off on its way: is the cable loose?") from e
        if not (photo.startswith(b"\xff\xd8") and photo.rstrip(b"\0").endswith(b"\xff\xd9")):
            raise EyeError(f"{self.name}: the photo is not a whole JPEG ({len(photo)} bytes)")
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(photo)
        return {"lens_position": float(headers["X-Lens-Position"]), "exposure_ms": float(headers["X-Exposure-Ms"]),
                "iso": float(headers["X-Iso"]), "zoom": float(headers["X-Zoom"]),
                "focus_locked": headers["X-Focus-Locked"] == "true"}

    def snapshot(self, path: str | Path, timeout: float = 20) -> Path:
        """The same call as phone.AdbCamera has, so either can be the machine's camera."""
        self.still(path)
        return Path(path)

    def preview(self) -> Iterator[bytes]:
        """Small live frames, as JPEG, for as long as they are read. The camera rests again once nobody looks."""
        with self._open("GET", "/preview.mjpg", 10) as stream:
            while True:
                try:
                    line = stream.readline()
                    size = None
                    while line.strip():
                        if line.lower().startswith(b"content-length:"):
                            size = int(line.split(b":")[1])
                        line = stream.readline()
                    if size is not None:
                        frame = stream.read(size)
                        if len(frame) < size:
                            return
                        yield frame
                    elif not line:                    # the end, not the blank line between two frames
                        return
                except (OSError, http.client.HTTPException) as e:
                    raise EyeError(f"{self.name}: the live picture broke off") from e

    def preview_frame(self) -> bytes:
        """The next live frame. For a moving picture read `preview()`: this opens the stream anew every time."""
        frames = self.preview()
        try:
            return next(frames)
        except StopIteration:
            raise EyeError(f"{self.name}: the live picture ended before its first frame") from None
        finally:
            frames.close()


class PixelEye(Eye):
    """The Pixel over the bed, by cable or over Wi-Fi. Photos come 3024 x 4032 with the phone's top up, which is the machine's front."""

    name = "Pixel"

    def __init__(self, serial: str = ""):
        self.serial, self.port, self.chosen = serial, 0, False

    def _run(self, *arguments: str, timeout: float = 15) -> str:
        # adb takes the only device there is without asking, even when that is an emulator and the phone is away.
        self.serial = self.serial or self._choose()
        command = [_adb(), *(["-s", self.serial] if self.serial else []), *arguments]
        try:
            done = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired as e:
            raise EyeError("Pixel: adb does not answer: unplug the cable and plug it in again") from e
        if done.returncode == 0:
            return done.stdout
        said = done.stderr.strip() or done.stdout.strip() or "adb failed"
        if "unauthorized" in said:
            raise EyeError("Pixel: tap Allow USB debugging on the phone")
        if self.serial and self.chosen and ("not found" in said or "offline" in said):
            self.serial, self.chosen = "", False      # the cable was pulled, or the phone left the Wi-Fi: look anew
            return self._run(*arguments, timeout=timeout)
        if "more than one" in said:
            raise EyeError("Pixel: several Android devices are plugged in, give the serial of one")
        if "no devices" in said or "not found" in said or "offline" in said:
            raise EyeError("Pixel: the phone is not plugged in, or its USB debugging is off")
        raise EyeError(f"Pixel: {said}")

    def _choose(self) -> str:
        """The phone when it hangs on a charger and is reached over Wi-Fi (Wireless debugging), or is there both ways:
        the cable is quicker, so it comes first."""
        def adb(*arguments: str) -> list[list[str]]:
            try:
                said = subprocess.run([_adb(), *arguments], capture_output=True, text=True, timeout=10).stdout
            except subprocess.TimeoutExpired:
                return []
            return [line.split() for line in said.splitlines() if line.strip()]

        def ready() -> list[str]:
            names = [line[0] for line in adb("devices") if line[1:] == ["device"] and not line[0].startswith("emulator-")]
            return [n for n in names if not self._wireless(n)] or names

        there = ready()
        if not there:
            for line in adb("devices"):               # the address it had before the router gave it another
                if line[1:] == ["offline"] and self._wireless(line[0]):
                    adb("disconnect", line[0])
        for wait in (0, 1, 2):                        # what adb hears of the network comes and goes
            if there:
                break
            time.sleep(wait)
            for line in adb("mdns", "services"):
                if len(line) == 3 and line[1].startswith("_adb-tls-connect"):
                    adb("connect", line[2])
            there = ready()
        if not there and any(line[0].startswith("emulator-") for line in adb("devices")):
            raise EyeError("Pixel: the phone is not plugged in, or its USB debugging is off")
        self.chosen = len(there) == 1 or bool(there) and all(self._wireless(n) for n in there)
        return there[0] if self.chosen else ""

    @staticmethod
    def _wireless(name: str) -> bool:
        return ":" in name or "._adb-tls-connect" in name

    def _forward(self) -> int:
        """A port on this Mac that leads to the app. One left by an earlier run is used again, so they do not pile up."""
        serial = self._run("get-serialno").strip()
        for line in self._run("forward", "--list").splitlines():
            match line.split():                       # adb adds an empty line
                case [owner, local, remote] if owner == serial and remote == f"tcp:{PORT}" and local.startswith("tcp:"):
                    return int(local[4:])
        return int(self._run("forward", "tcp:0", f"tcp:{PORT}"))

    def _connect(self, timeout: float) -> http.client.HTTPConnection:
        self.port = self.port or self._forward()
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)

    def _start(self) -> None:
        self.port = 0                                 # the forward is gone if the phone was unplugged
        if "mWakefulness=Awake" not in self._run("shell", "dumpsys power | grep mWakefulness="):
            self._run("shell", "input keyevent KEYCODE_WAKEUP")
            time.sleep(1)
        if "isKeyguardShowing=true" in self._run("shell", "dumpsys window | grep isKeyguardShowing || true"):
            raise EyeError("Pixel: the phone is locked: unlock it")
        said = self._run("shell", f"am start -n {APP}/.MainActivity 2>&1 || true")
        if "Error" in said:
            raise EyeError("Pixel: the Printer Eye app is not installed: see apps/eye-android")
        self._await_app()


class _Tunnel(http.client.HTTPConnection):
    """HTTP over a socket that is already connected."""

    def __init__(self, tunnel: socket.socket):
        super().__init__("127.0.0.1", PORT)
        self.sock = tunnel

    def connect(self) -> None:
        raise ConnectionError("the tunnel is closed")


class IPadEye(Eye):
    """The iPad at the machine's side. Photos come as the sensor sees them, whichever way the iPad is turned."""

    name = "iPad"

    def __init__(self, udid: str = "", usbmuxd: str = USBMUXD):
        self.udid, self.usbmuxd = udid, usbmuxd

    @staticmethod
    def _ask(tunnel: socket.socket, message: dict) -> dict:
        """usbmuxd speaks property lists, each behind four little-endian numbers: length, version 1, kind 8, tag."""
        body = plistlib.dumps({"ClientVersionString": "writemachine", "ProgName": "writemachine", **message})
        tunnel.sendall(struct.pack("<4I", 16 + len(body), 1, 8, 1) + body)

        def take(count: int) -> bytes:
            got = b""
            while len(got) < count:
                more = tunnel.recv(count - len(got))
                if not more:
                    raise ConnectionError("usbmuxd hung up")
                got += more
            return got

        return plistlib.loads(take(struct.unpack("<4I", take(16))[0] - 16))

    def _dial(self, timeout: float) -> socket.socket:
        tunnel = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        tunnel.settimeout(timeout)
        try:
            tunnel.connect(self.usbmuxd)
        except OSError as e:
            tunnel.close()
            raise EyeError(f"iPad: macOS's USB service does not answer at {self.usbmuxd}") from e
        return tunnel

    def _device(self, timeout: float) -> dict:
        with self._dial(timeout) as line:
            devices = [d["Properties"] for d in self._ask(line, {"MessageType": "ListDevices"}).get("DeviceList", [])]
        # Paired devices also show up over Wi-Fi; only the cable counts.
        devices = [d for d in devices if d.get("ConnectionType") == "USB"]
        if self.udid:
            wanted = self.udid.replace("-", "")       # newer ids are written with and without the dash
            devices = [d for d in devices if d["SerialNumber"].replace("-", "") == wanted]
        else:
            devices = [d for d in devices if d.get("ProductID") == IPAD]
        if not devices:
            raise EyeError("iPad: it is not plugged in, or it does not trust this Mac yet (tap Trust on it)")
        if len(devices) > 1:
            raise EyeError("iPad: several iPads are plugged in, give the udid of one")
        return devices[0]

    def _connect(self, timeout: float) -> http.client.HTTPConnection:
        device = self._device(timeout)
        tunnel = self._dial(timeout)
        try:
            # The port travels in network byte order inside a little-endian world: hence htons.
            said = self._ask(tunnel, {"MessageType": "Connect", "DeviceID": device["DeviceID"], "PortNumber": socket.htons(PORT)})
            if said.get("Number") != 0:
                raise ConnectionRefusedError("nobody listens on the iPad")
        except BaseException:
            tunnel.close()
            raise
        return _Tunnel(tunnel)

    def _start(self) -> None:
        udid = self._device(5)["SerialNumber"]
        try:
            done = subprocess.run(["xcrun", "devicectl", "device", "process", "launch", "--device", udid, APP],
                                  capture_output=True, text=True, timeout=60)
        except FileNotFoundError as e:
            raise EyeError("iPad: open the Printer Eye app by hand (starting it from here needs Xcode)") from e
        except subprocess.TimeoutExpired as e:
            raise EyeError("iPad: it does not answer: is it unlocked?") from e
        if done.returncode != 0:
            said = done.stderr + done.stdout
            if re.search(r"\bLocked\b|was not, or could not be, unlocked|device is locked", said, re.I):
                raise EyeError("iPad: it is locked: unlock it")
            if re.search(r"not installed|not found|FBSOpenApplicationServiceErrorDomain error 4\b", said, re.I):
                raise EyeError("iPad: the Printer Eye app is not installed: see apps/eye-ios")
            if re.search(r"not been explicitly trusted|invalid code signature|Security", said):
                raise EyeError("iPad: trust the developer in Settings, General, VPN & Device Management")
            # The first line is always the same; the cause stands further down.
            why = re.search(r"NSLocalizedFailureReason = (.+)", said) or re.search(r"(\S.*)", said)
            raise EyeError(f"iPad: the app did not start: {why[1] if why else 'no reason given'}")
        self._await_app()
