"""Talks to the machine through Moonraker, Klipper's web interface. Standard library only."""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path


class MachineError(RuntimeError):
    pass


class Moonraker:
    def __init__(self, host: str = "http://writemachine.local", snapshot_path: str = "/webcam/?action=snapshot", timeout: float = 30.0,
                 camera: "PhoneCamera | None" = None):
        self.host = host.rstrip("/")
        self.snapshot_path = snapshot_path
        self.timeout = timeout
        self.camera = camera            # a phone on the camera arm, when there is no Pi camera

    def _request(self, method: str, path: str, data: bytes | None = None, headers: dict | None = None, timeout: float | None = None) -> bytes:
        request = urllib.request.Request(self.host + path, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
                return response.read()
        except Exception as error:  # the reason is passed on in full; nothing is retried silently
            raise MachineError(f"{method} {path}: {error}") from error

    def _json(self, method: str, path: str, **kwargs) -> dict:
        return json.loads(self._request(method, path, **kwargs) or b"{}")

    def gcode(self, script: str, timeout: float = 600.0) -> None:
        """Runs G-code and waits until Klipper has accepted all of it."""
        self._json("POST", "/printer/gcode/script?" + urllib.parse.urlencode({"script": script}), timeout=timeout)

    def upload(self, name: str, text: str) -> str:
        boundary = uuid.uuid4().hex
        body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
                f"Content-Type: text/plain\r\n\r\n{text}\r\n--{boundary}--\r\n").encode()
        self._json("POST", "/server/files/upload", data=body, headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        return name

    def state(self) -> dict:
        result = self._json("GET", "/printer/objects/query?print_stats&toolhead&webhooks")["result"]["status"]
        return {"print": result["print_stats"]["state"], "klipper": result["webhooks"]["state"],
                "homed": result["toolhead"].get("homed_axes", ""), "position": result["toolhead"].get("position")}

    def paper_z(self) -> float | None:
        """The height the pen last touched paper at (FIND_PAPER), or None if the machine has not probed."""
        try:
            status = self._json("GET", "/printer/objects/query?probe")["result"]["status"]
            return float(status["probe"]["last_z_result"])
        except (MachineError, KeyError, TypeError, ValueError):
            return None

    def run_file(self, name: str, text: str, poll: float = 2.0, limit_s: float = 3600.0) -> None:
        """Uploads a program, runs it, and returns when it has finished. Raises if it stops any other way."""
        self.upload(name, text)
        self._json("POST", "/printer/print/start?" + urllib.parse.urlencode({"filename": name}))
        started = time.time()
        while True:
            time.sleep(poll)
            state = self.state()
            if state["klipper"] != "ready":
                raise MachineError(f"Klipper is {state['klipper']}")
            if state["print"] == "complete":
                return
            if state["print"] in ("error", "cancelled"):
                raise MachineError(f"program {name} ended as {state['print']}")
            if time.time() - started > limit_s:
                raise MachineError(f"program {name} still running after {limit_s:.0f} s")

    def snapshot(self, path: str | Path) -> Path:
        if self.camera is not None:
            return self.camera.snapshot(path)
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self._request("GET", self.snapshot_path))
        return path

    def cancel(self) -> None:
        """Ends the running program; Klipper's own cancel lifts nothing, so the pen is lifted after it."""
        self._json("POST", "/printer/print/cancel")
        self.gcode("PEN_UP")

    def emergency_stop(self) -> None:
        """Cuts the motors at once. Klipper must be restarted afterwards."""
        self._json("POST", "/printer/emergency_stop")


class PhoneCamera:
    """An Android phone as the machine's camera, through the "IP Webcam" app on the same Wi-Fi.

    Start the app's server on the phone and give its address here, such as http://192.168.1.50:8080.
    `/photoaf.jpg` focuses and takes a full-size photo; `/photo.jpg` takes one without refocusing. For camera
    calibration to hold, focus must not move between photos: set focus mode to "fixed" or "manual" in the app once
    the page is sharp, and use focus=False.
    VERIFY the two addresses against the app's own page (open the phone's address in a browser): versions differ.
    """

    def __init__(self, address: str, focus: bool = False, timeout: float = 30.0):
        self.address = address.rstrip("/")
        self.focus = focus
        self.timeout = timeout

    def snapshot(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        url = self.address + ("/photoaf.jpg" if self.focus else "/photo.jpg")
        try:
            with urllib.request.urlopen(url, timeout=self.timeout) as response:
                data = response.read()
        except Exception as error:
            raise MachineError(f"phone camera at {self.address} did not answer: {error}. Is IP Webcam's server started and the phone on this Wi-Fi?") from error
        if not data.startswith(b"\xff\xd8"):
            raise MachineError(f"phone camera at {url} did not send a photo")
        path.write_bytes(data)
        return path


class DryRun:
    """Stands in for the machine: saves every program to a folder and takes its photos from files you supply."""

    def __init__(self, folder: str | Path, photos: list[str | Path] | None = None):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.photos = [Path(p) for p in photos or []]
        self.log: list[str] = []

    def gcode(self, script: str, timeout: float = 0) -> None:
        self.log.append(script)

    def run_file(self, name: str, text: str, **_) -> None:
        (self.folder / name).write_text(text)
        self.log.append(f"run {name}")

    def paper_z(self) -> float | None:
        return None

    def state(self) -> dict:
        return {"print": "standby", "klipper": "ready", "homed": "xyz", "position": [0, 0, 0, 0]}

    def snapshot(self, path: str | Path) -> Path:
        if not self.photos:
            raise MachineError("dry run has no more photos")
        source = self.photos.pop(0)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(source.read_bytes())
        return Path(path)
