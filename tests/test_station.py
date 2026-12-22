"""The plotter on the desk: homing it, finding the sheet from above, sharing its port. Nothing is plugged in."""
import json
import tempfile
import threading
from pathlib import Path

import cv2
import numpy as np
import pytest

from writemachine import bed, daemon, legacy, station
from writemachine.registration import Camera, apply_homography


class Board(legacy.SimulatedPort):
    """Answers like SimplePlotter: which firmware, and which axes are homed."""

    def __init__(self, version="1.3.0"):
        super().__init__()
        self.version, self.homed = version, set()

    def write(self, data):
        line = data.decode().strip()
        if line.startswith("G28"):
            self.homed |= set(line[3:].split()) or set("XYZ")
        if line == "M115":
            self.queue.append(f"FIRMWARE_NAME:SimplePlotter FIRMWARE_VERSION:{self.version} PROTOCOL_VERSION:1.0\n".encode())
        if line == "M503":
            says = " ".join(f"{a}:{'true' if a in self.homed else 'false'}" for a in "XYZ")
            self.queue.append(f"// Homed: {says}\n".encode())
        super().write(data)


@pytest.fixture
def board(monkeypatch, tmp_path):
    port = Board()
    with tempfile.TemporaryDirectory(dir="/tmp") as short:              # a socket's path may not be long
        path = Path(short) / "p.sock"
        server = daemon.serve(port, path)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        monkeypatch.setattr(daemon, "SOCKET", path)
        config = tmp_path / "old_plotter.json"
        config.write_text(json.dumps({"pen_up_z": 1.5, "pen_down_z": 0.25, "z_scale": 0.5}))
        monkeypatch.setattr(station, "PLOTTER", config)
        yield port
        server.shutdown()
        server.server_close()


def moves(port):
    return [l for l in port.sent if l.startswith(("G0", "G1", "G28"))]


def test_homing_is_one_axis_at_a_time_with_no_move_between(board):
    station.home()
    assert moves(board)[:3] == ["G28 Z", "G28 X", "G28 Y"]
    assert "G28" not in board.sent                                      # it would run the carriage into the frame
    assert moves(board)[3] == "G1 Z20.00 F600"                          # 10 mm for real


def test_nothing_moves_before_homing(board):
    for act in (station.set_pen, station.lift_pen):
        with pytest.raises(legacy.PlotterError, match="not homed"):
            act()
    assert moves(board) == []


def test_new_firmware_with_the_old_scale_is_refused(board):
    board.version = "1.5.0"
    with pytest.raises(legacy.PlotterError, match="z_scale 1.0"):
        station.home()
    assert moves(board) == []


def test_a_page_is_written_through_the_daemon(board, tmp_path):
    station.home()
    program = tmp_path / "page.gcode"
    program.write_text("; page\nG90\nG1 Z3.00 F600\nG0 X50.00 Y50.00 F6000\nG1 Z0.50 F600\nG1 X60.00 Y50.00 F1800\nG1 Z3.00 F600\n")
    assert station.write(program)["state"] == "done"
    assert board.sent[-1] == "G0 X0 Y0 F3000" and board.sent[-2] == "G1 Z10.00 F600"


def test_an_error_lifts_the_pen(board):
    board.refuse = ("G1 X999",)
    link = daemon.DaemonLink("G1 Z3.00 F600", sleep=lambda s: None)
    with pytest.raises(legacy.PlotterError, match="out of bounds"):
        link.stream(["G1 Z0.50 F600", "G1 X999 Y1", "G1 X1 Y1"])
    assert board.sent[-1] == "G1 Z3.00 F600" and "G1 X1 Y1" not in board.sent


# A plate seen from above by a slightly turned camera, 6 px per mm, at a known place.
TO_BED = np.array([[1 / 6, 0.002, -12.0], [-0.002, 1 / 6, -22.0], [0, 0, 1.0]])


def plate_photo(sheet=None):
    rng = np.random.default_rng(3)
    photo = np.full((1700, 1650, 3), 90, np.uint8)
    to_photo = np.linalg.inv(TO_BED)
    plate = apply_homography(to_photo, np.array([[14, 3], [234, 3], [234, 223], [14, 223]], float))
    stains = cv2.resize(rng.integers(120, 200, (170, 165), np.uint8), (1650, 1700), interpolation=cv2.INTER_CUBIC)
    mask = cv2.fillConvexPoly(np.zeros(photo.shape[:2], np.uint8), plate.astype(int), 255)
    photo[mask > 0] = stains[mask > 0][:, None]
    if sheet is not None:
        cv2.fillConvexPoly(photo, apply_homography(to_photo, sheet).round().astype(int), (238, 242, 242))
    return np.clip(photo + rng.normal(0, 3, photo.shape), 0, 255).astype(np.uint8)


CAMERA = Camera(to_bed=TO_BED, height_mm=282.0, centre=(122.0, 82.0))


def test_a_sheet_is_found_where_it_lies():
    sheet = np.array([[40, 12], [188, 15], [184, 205], [36, 202]], float)
    found = bed.find_paper(plate_photo(sheet), CAMERA)
    assert found is not None and np.linalg.norm(found - sheet, axis=1).max() < 1.0


def test_an_empty_plate_is_not_a_sheet():
    assert bed.find_paper(plate_photo(), CAMERA) is None


def test_text_runs_along_the_top_of_a_turned_sheet():
    a = np.radians(2)
    place = station.SheetPlacement(np.array([40.0, 12.0]), a)
    np.testing.assert_allclose(place.machine(np.array([[0, 0], [100, 0], [0, 100]])),
                               [[40, 12], [40 + 100 * np.cos(a), 12 + 100 * np.sin(a)], [40 - 100 * np.sin(a), 12 + 100 * np.cos(a)]])
