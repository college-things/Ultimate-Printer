"""The Pixel over the bed, driven through its USB cable (adb). No app on the phone, no network."""
from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

FOLDER = "/sdcard/DCIM/Camera"
OPEN = "am start -a android.media.action.STILL_IMAGE_CAMERA"


class PhoneError(RuntimeError):
    pass


def _adb() -> str:
    found = shutil.which("adb") or str(Path.home() / "Library/Android/sdk/platform-tools/adb")
    if not Path(found).exists():
        raise PhoneError("adb is not installed (Android platform-tools)")
    return found


class AdbCamera:
    def __init__(self, serial: str = "", keep_on_phone: bool = False):
        self.serial, self.keep = serial, keep_on_phone

    def _run(self, *arguments: str, timeout: float = 30) -> str:
        command = [_adb(), *(["-s", self.serial] if self.serial else []), *arguments]
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        if done.returncode != 0:
            raise PhoneError(done.stderr.strip() or done.stdout.strip() or "adb failed")
        return done.stdout

    def _photos(self) -> set[str]:
        # Names being written start with a dot or end in .pending; only finished photos count.
        names = self._run("shell", f"ls {FOLDER}").split()
        return {n for n in names if n.lower().endswith(".jpg") and not n.startswith(".")}

    def snapshot(self, path: str | Path, timeout: float = 20) -> Path:
        """Takes one photo and brings it here. The copy this call made on the phone is removed again."""
        if "mWakefulness=Awake" not in self._run("shell", "dumpsys power | grep mWakefulness="):
            self._run("shell", "input keyevent KEYCODE_WAKEUP")
        if "GoogleCamera" not in self._run("shell", "dumpsys activity activities | grep -E 'ResumedActivity' || true"):
            self._run("shell", OPEN)
            time.sleep(3)
        before = self._photos()
        self._run("shell", "input keyevent KEYCODE_CAMERA")
        started = time.monotonic()
        while time.monotonic() - started < timeout:
            time.sleep(0.7)
            new = sorted(self._photos() - before)
            if new:
                break
        else:
            raise PhoneError("the phone took no photo: is it unlocked, with the camera app in front?")
        remote, size = f"{FOLDER}/{new[-1]}", ""
        while True:                                   # wait until the file stops growing
            now = self._run("shell", f"stat -c %s {remote}").strip()
            if now == size and now != "0":
                break
            size = now
            time.sleep(0.4)
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._run("pull", remote, str(path), timeout=60)
        if not self.keep:
            self._run("shell", f"rm {remote}")
        return path
