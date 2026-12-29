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

    def __init__(self, version="1.6.1"):
        super().__init__(version=version)
        self.homed, self.lost = set(), 0

    def write(self, data):
        line = data.decode().strip()
        if line.startswith("G28"):
            self.homed |= set(line[3:].split()) or set("XYZ")
            self.queue.append(f"// Homing {line[-1]}: Switch at={self.lost} steps\n".encode())
        if line.startswith("G92 Z") and line.endswith(" S1"):
            self.homed.add("Z")
        if line == "M503":
            says = " ".join(f"{a}:{'true' if a in self.homed else 'false'}" for a in "XYZ")
            self.queue.append(f"// Homed: {says}\n".encode())
        super().write(data)


class Eye:
    """A phone that is there but sees nothing."""
    taps = 0

    def status(self):
        return {"focus_locked": True, "stop_pressed": Eye.taps}


@pytest.fixture
def board(monkeypatch, tmp_path):
    port = Board()
    with tempfile.TemporaryDirectory(dir="/tmp") as short:              # a socket's path may not be long
        path = Path(short) / "p.sock"
        server = daemon.serve(port, path)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        monkeypatch.setattr(daemon, "SOCKET", path)
        config = tmp_path / "old_plotter.json"
        config.write_text(json.dumps({"z_scale": 1.0}))
        monkeypatch.setattr(station, "PLOTTER", config)
        monkeypatch.setattr(station, "PEN", tmp_path / "pen.json")
        monkeypatch.setattr(station, "UNREADABLE", tmp_path / "unreadable")
        monkeypatch.setattr(station, "eye", lambda: Eye())
        monkeypatch.setattr(station, "LEFT_LOW", tmp_path / "height-unknown")
        monkeypatch.setattr(station, "PARKED", tmp_path / "parked.jpg")
        yield port
        server.shutdown()
        server.server_close()


def moves(port):
    return [l for l in port.sent if l.startswith(("G0", "G1", "G28"))]


def test_homing_brings_z_down_beside_the_notebook(board):
    station.home()
    assert moves(board) == ["G1 Z5 F300", "G28 X", "G28 Y", "G28 Z", "G1 Z25.00 F600"]
    assert board.sent.index("G91") < board.sent.index("G1 Z5 F300") < board.sent.index("G90")


def test_nothing_moves_before_homing(board):
    for act in (lambda: station.set_pen(5.0), station.park):
        with pytest.raises(legacy.PlotterError, match="not homed"):
            act()
    assert moves(board) == []


def test_firmware_that_homes_everything_at_once_is_refused(board):
    board.version = "1.5.0"
    with pytest.raises(legacy.PlotterError, match="flash firmware"):
        station.home()
    assert moves(board) == []


def test_the_pencil_is_set_where_it_will_write(board):
    station.home()
    z = station.set_pen(5.0, 100, 100)
    pen = station.Pen()
    assert z == 5.0 + pen.z_offset
    assert board.sent[-3:] == [f"G0 X{100 - pen.dx:.1f} Y{100 - pen.dy:.1f} F3000", f"G1 Z{z:.2f} F300", "M400"]
    assert pen.down(5.0) < z < pen.up(5.0)
    with pytest.raises(legacy.PlotterError, match="cannot reach"):
        station.set_pen(5.0, 100, 10)                                   # behind the pencil's reach
    with pytest.raises(legacy.PlotterError, match="cannot reach"):
        station.set_pen(5.0, 30, 100)                                   # the coin pocket would meet the left Z screw


PAGE = "; page\nG90\nG1 Z10.00 F600\nG0 X50.00 Y50.00 F6000\nG1 Z6.00 F600\nG1 X60.00 Y50.00 F1800\n; pause 0.01\nG1 Z10.00 F600\nM400\n"


def test_a_page_is_written_through_the_daemon(board, tmp_path):
    station.home()
    program = tmp_path / "page.gcode"
    program.write_text(PAGE)
    assert station.write(program)["state"] == "done"
    assert "G1 X60.00 Y50.00 F1800" in board.sent
    assert moves(board)[-2:] == ["G1 Z25.00 F600", "G0 X234.0 Y0 F6000"] and board.sent[-1] in ("M400", "M810 S0")


@pytest.mark.parametrize("line", ["G1 X240 Y5 F900", "G1 X60 Y-1 F900", "G0 X49 Y50 F900", "G28", "M500", "G1 X1.0 Y1.0 F1800" + "0" * 60])
def test_a_program_with_a_wrong_line_does_not_start(board, tmp_path, line):
    station.home()
    before = len(board.sent)
    program = tmp_path / "page.gcode"
    program.write_text(PAGE + line + "\n")
    with pytest.raises(ValueError):
        station.write(program)
    assert len(board.sent) == before


def test_inkwell_is_told_where_the_tip_is(board, tmp_path, monkeypatch):
    tool = tmp_path / "inkplot"
    tool.write_text("#!/bin/sh\nwhile [ $# -gt 0 ]; do [ \"$1\" = --out ] && out=$2; [ \"$1\" = --text ] && text=$2; shift; done\n"
                    "grep -q fail \"$text\" && { echo 'No page was found.' >&2; exit 3; }\n"
                    "echo '{\"height_mm\": 5, \"corners_mm\": []}' > $out/page.json\n"
                    f"printf '{PAGE.replace(chr(10), chr(92) + 'n')}' > $out/job.gcode; echo '{{\"strokes\": 1}}' > $out/report.json\n")
    tool.chmod(0o755)
    monkeypatch.setattr(station, "INKPLOT", tool)
    text = tmp_path / "text.txt"
    text.write_text("hello")
    assert station.prepare(text, tmp_path / "job", photo_path=tmp_path / "bed.jpg") == {"strokes": 1}
    told = json.loads((tmp_path / "job" / "settings.json").read_text())
    pen = station.Pen()
    assert told["pen_offset_x"] == pen.dx and told["pen_down_mm"] == -pen.press_mm and told["reach"]["min_y"] == pen.dy
    text.write_text("fail")
    with pytest.raises(ValueError, match="No page was found"):
        station.prepare(text, tmp_path / "job", photo_path=tmp_path / "bed.jpg")
    assert moves(board) == []


def test_a_pen_that_reaches_too_deep_is_not_driven_into_the_plate(board):
    pen = station.Pen(z_offset=6.2, touched_mm=1.0)
    pen.save()
    with pytest.raises(ValueError, match="take it out"):
        station.home()
    assert moves(board) == []
    station.home(pen_out=True)
    assert station.homed()


def test_a_long_pen_goes_on_from_the_height_a_person_vouches_for(board):
    station.Pen(z_offset=6.2, touched_mm=1.0, lift_speed=10).save()
    with pytest.raises(legacy.PlotterError, match="2.0.3"):
        station.resume(25)
    board.version = "2.0.3"
    with pytest.raises(ValueError, match="dragged"):
        station.resume(6)
    assert moves(board) == []
    station.resume(25)
    assert station.homed() and moves(board) == ["G28 X", "G28 Y"]       # never Z
    assert board.sent.index("G92 Z25.00 S1") < board.sent.index("G28 X") and "M203 Z10" in board.sent


def test_after_a_power_cut_the_height_is_not_taken_on_trust(board, monkeypatch):
    """The pen stood on the paper when the power went. Taken for parked, it would have been driven 15 mm into the page."""
    station.Pen(z_offset=6.2, touched_mm=1.0, lift_speed=10).save()
    board.version = "2.1.0"
    station.home(pen_out=True)
    asked = daemon.ask
    monkeypatch.setattr(daemon, "ask", lambda what, **k: {"job": {"state": "failed"}} if what["do"] == "status" else
                        {} if what["do"] == "run" else (_ for _ in ()).throw(legacy.PlotterError("Device not configured")))
    assert station._run(["G1 X1"], "G1 Z25 F600")["state"] == "failed"
    monkeypatch.setattr(daemon, "ask", asked)
    assert station.LEFT_LOW.exists() and not station.homed()
    with pytest.raises(ValueError, match="height is not known"):
        station.resume(25)
    station.home(pen_out=True)
    assert station.homed()
    station.resume(25)


@pytest.mark.parametrize("higher", [None, 0.0, 6.4])
def test_after_a_power_cut_the_height_is_read_from_a_photo(board, monkeypatch, higher):
    station.Pen(z_offset=6.2, touched_mm=1.0, lift_speed=10).save()
    board.version = "2.1.0"
    cv2.imwrite(str(station.PARKED), np.zeros((40, 30, 3), np.uint8))
    station.LEFT_LOW.touch()

    def lower(known, look, down):
        if higher is None:
            down(3.0)
            raise ValueError("no head to be seen")
        down(higher)

    monkeypatch.setattr(station, "lower_to_known", lower)
    monkeypatch.setattr(station, "shifts", lambda known, now: None)
    monkeypatch.setattr(station, "glance", lambda path: None)
    if higher is None:
        for _ in range(2):
            with pytest.raises(ValueError, match="height is not known.*no head"):
                station.resume()
        assert not station.homed() and board.sent.count("G92 Z0.00 S1") + board.sent.count("G92 Z0 S1") == 1
        assert [l for l in moves(board) if l.startswith("G1")][-1] == "G1 Z15.000 F600"
        return
    station.resume()
    assert station.homed() and "G28 Z" not in board.sent
    assert board.sent.index("G1 Z15.00 F300") < board.sent.index("G28 X")
    assert board.sent.index(f"G1 Z{15 - higher:.3f} F600") < len(board.sent) - 1 - board.sent[::-1].index("G92 Z25.00 S1")


def test_a_faster_lift_is_kept_only_if_no_step_was_lost(board):
    station.home()
    assert "M203 Z5" in board.sent
    board.lost = 120                                                    # 0.15 mm
    assert station.test_lifts(12) == {"speed": 12, "off_mm": 0.15, "kept": False}
    assert station.Pen.load().lift_speed == 5 and [l for l in board.sent if l.startswith("M203")][-1] == "M203 Z5"
    board.lost = -8
    assert station.test_lifts(10)["kept"]
    assert station.Pen.load().lift_speed == 10 and [l for l in board.sent if l.startswith("M203")][-1] == "M203 Z10"
    low = [float(l.split("Z")[1].split()[0]) for l in board.sent[board.sent.index("G90"):] if l.startswith("G1 Z")]
    assert min(low) >= 8
    with pytest.raises(ValueError):
        station.test_lifts(30)


def test_a_touched_height_is_used_for_the_same_notebook(board, tmp_path, monkeypatch):
    asked, height = [], [6.4]

    def inkplot(*ask):
        asked.append(ask)
        (tmp_path / "page.json").write_text(json.dumps({"height_mm": height[0], "corners_mm": [[50, 20], [200, 20], [200, 220], [50, 220]]}))
        (tmp_path / "job.gcode").write_text(PAGE)
        (tmp_path / "report.json").write_text("{}")

    monkeypatch.setattr(station, "_inkplot", inkplot)
    station.learn_pen({"dx": 0, "dy": 0, "touch": 0.5}, 6.0)
    station.prepare(tmp_path / "t.txt", tmp_path, photo_path=tmp_path / "bed.jpg")
    assert asked[-1][asked[-1].index("--height") + 1] == "6.0"
    assert [asked[-1][i + 1] for i, word in enumerate(asked[-1]) if word == "--touch"] == \
        ["65.00,40.00,6.00", "185.00,40.00,6.00", "185.00,200.00,6.00", "65.00,200.00,6.00"]     # level, whatever the photo says
    station.copy(tmp_path / "o.jpg", tmp_path, part="0,1,20,5", photo_path=tmp_path / "bed.jpg", touches=[(80, 100, 5.0), (180, 100, 7.0)])
    assert asked[-1][0] == "copy" and asked[-1][asked[-1].index("--part") + 1] == "0,1,20,5"
    assert "65.00,40.00,4.70" in asked[-1] and "185.00,200.00,7.10" in asked[-1]
    height[0] = 9.0                                                     # another notebook
    station.prepare(tmp_path / "t.txt", tmp_path, photo_path=tmp_path / "bed.jpg")
    assert "--height" not in asked[-1] and "--touch" not in asked[-1]


@pytest.mark.parametrize("ready", [True, False])
def test_words_nobody_read_back_are_planned_again(board, tmp_path, monkeypatch, ready):
    asked = []

    def inkplot(*ask, patience=0):
        asked.append(ask[0])
        (tmp_path / "page.json").write_text(json.dumps({"height_mm": 5, "corners_mm": []}))
        (tmp_path / "job.gcode").write_text(PAGE)
        (tmp_path / "report.json").write_text(json.dumps({"words": 40, "words_read": 30 if ready and "--patience" in ask else 0}))

    monkeypatch.setattr(station, "_inkplot", inkplot)
    report = station.prepare(tmp_path / "t.txt", tmp_path, photo_path=tmp_path / "bed.jpg")
    assert asked == ["page", "plan", "plan"]
    assert report.get("unchecked", False) is not ready


def test_short_lifts_and_light_strokes_are_only_for_paper_that_was_touched(tmp_path):
    guessed = json.loads(station._settings(tmp_path).read_text())
    touched = json.loads(station._settings(tmp_path, touched=True).read_text())
    assert guessed["pen_hop_mm"] == guessed["pen_up_mm"]
    assert guessed["realism"] == 0 and touched["realism"] == 1
    assert touched["pen_down_mm"] < 0 < touched["pen_hop_mm"] < touched["pen_up_mm"]


def test_over_a_thick_notebook_the_pen_is_lifted_high_even_when_it_was_touched(tmp_path):
    thin = json.loads(station._settings(tmp_path, touched=True, height=1).read_text())
    thick = json.loads(station._settings(tmp_path, touched=True, height=3.3).read_text())
    assert thick["pen_hop_mm"] == thick["pen_up_mm"] == thin["pen_up_mm"] + station.ARCH


def test_a_tap_on_the_phone_stops_the_pen(board, tmp_path, monkeypatch):
    station.home()
    program = tmp_path / "page.gcode"
    program.write_text(PAGE.replace("; pause 0.01", "; pause 1.5\n" + "G1 X61.00 Y50.00 F1800\n; pause 1.5\n" * 3))
    asked = iter(range(100))
    monkeypatch.setattr(Eye, "status",
                        lambda self: {"focus_locked": True, "stop_pressed": int(next(asked) > 1)}, raising=False)
    assert station.write(program)["state"] == "stopped"
    assert moves(board)[-1] == f"G1 Z{station.PARK_Z:.2f} F600"


def test_an_error_lifts_the_pen(board):
    board.refuse = ("G1 X999",)
    link = daemon.DaemonLink("G1 Z3.00 F600", sleep=lambda s: None)
    with pytest.raises(legacy.PlotterError, match="out of bounds"):
        link.stream(["G1 Z0.50 F600", "G1 X999 Y1", "G1 X1 Y1"])
    assert moves(board)[-1] == "G1 Z3.00 F600"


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


def test_the_test_marks_say_where_the_tip_is_and_when_it_touches():
    # The page is squared, 5 mm up; the tip is really 1.4, -0.9 mm from where it is thought to be and touches 0.6 lower.
    paper, off, touch = 5.0, np.array([1.4, -0.9]), -0.6
    pen, scale, rng = station.Pen(), 6, np.random.default_rng(5)
    before = np.full((1700, 1650, 3), 225, np.uint8)
    to_photo = np.linalg.inv(TO_BED)

    def draw(photo, a, b, colour, width):
        centre = np.array(CAMERA.centre)
        ends = apply_homography(to_photo, centre + (np.array([a, b], float) - centre) / (1 - paper / CAMERA.height_mm))
        cv2.line(photo, *[(e * 16).round().astype(int).tolist() for e in ends], colour, width, cv2.LINE_AA, 4)

    for k in range(0, 200, 5):
        draw(before, (20 + k, 20), (20 + k, 210), (205, 180, 170), 1)
        draw(before, (20, 20 + k), (210, 20 + k), (205, 180, 170), 1)
    after = before.copy()
    at, down = None, False
    for line in station.test_program(paper, 60.0, 90.0, pen):
        words = {w[0]: float(w[1:]) for w in line.split() if w[0] in "XYZ"}
        if "Z" in words:
            down = words["Z"] <= pen.touch(paper) + touch + 1e-6
        if "X" in words:
            to = np.array([words["X"] + pen.dx, words["Y"] + pen.dy]) + off
            if down and at is not None:
                draw(after, at, to, (110, 110, 110), 3)
            at = to
    before, after = (np.clip(p + rng.normal(0, 3, p.shape), 0, 255).astype(np.uint8) for p in (before, after))
    found = station.read_test(before, after, CAMERA, paper, 60.0, 90.0, pen)
    assert abs(found["dx"] - off[0]) < 0.12 and abs(found["dy"] - off[1]) < 0.12
    assert found["touch"] == -1.0                                       # the first tick at or below the real touch
    with pytest.raises(ValueError, match="cannot be made out"):
        station.read_test(before, np.roll(before, 0), CAMERA, paper, 60.0, 90.0, pen)


@pytest.mark.parametrize("brightness, set_anew", [(120, 0), (4, 1), (255, 1)])
def test_the_camera_is_set_anew_when_the_light_has_changed(board, tmp_path, monkeypatch, brightness, set_anew):
    class Lit(Eye):
        locks, light = 0, brightness

        def snapshot(self, path):
            cv2.imwrite(str(path), np.full((640, 480, 3), Lit.light, np.uint8))

        def relight(self):                                # never the focus: it sets the scale of the calibration
            Lit.locks, Lit.light = Lit.locks + 1, 120

    monkeypatch.setattr(station, "eye", lambda: Lit())
    assert station.glance(tmp_path / "a.jpg").mean() == pytest.approx(120, abs=2) and Lit.locks == set_anew
    assert moves(board) == []


@pytest.mark.parametrize("room, lamp, lit, lights", [("lit", True, True, 0), ("dark", True, True, 1), ("dark", False, False, 1)])
def test_the_phone_lights_a_dark_room(board, tmp_path, monkeypatch, room, lamp, lit, lights):
    class Phone(Eye):
        asked, on = 0, False

        def status(self):
            dark = room == "dark" and not Phone.on
            return {"focus_locked": True, "torch": Phone.on, "exposure_ms": 30 if not dark else 300, "iso": 100 if not dark else 1100}

        def snapshot(self, path):
            cv2.imwrite(str(path), np.full((64, 48, 3), 60 if room == "dark" and not Phone.on else 130, np.uint8))

        def torch(self, on):
            Phone.asked += 1
            if not lamp:
                raise station.EyeError("no such request")
            Phone.on = on

    monkeypatch.setattr(station, "eye", lambda: Phone())
    monkeypatch.setattr(station.time, "sleep", lambda seconds: None)
    for _ in range(2 if lamp else 1):                     # a lamp that burns is not asked for again
        assert station.glance(tmp_path / "a.jpg").mean() == pytest.approx(130 if lit else 60, abs=2)
    assert Phone.asked == lights and moves(board) == []


def test_the_lamp_comes_first_when_it_is_too_dark_to_focus(board, tmp_path, monkeypatch):
    done = []

    class Phone(Eye):
        def status(self):
            return {"focus_locked": "lock" in done, "torch": "torch" in done, "exposure_ms": 30, "iso": 100}

        def lock(self):
            if "torch" not in done:
                raise station.EyeError("nothing sharp to focus on")
            done.append("lock")

        def torch(self, on):
            done.append("torch")

        def snapshot(self, path):
            cv2.imwrite(str(path), np.full((64, 48, 3), 130, np.uint8))

    monkeypatch.setattr(station, "eye", lambda: Phone())
    station.glance(tmp_path / "a.jpg")
    assert done == ["torch", "lock"]


@pytest.fixture
def plate(tmp_path, monkeypatch):
    """Photos of the plate without a camera: which ones are known, and what the scratches on them say."""
    camera = Camera(np.eye(3), 280.0, (120.0, 80.0))
    monkeypatch.setattr(station, "OUT", tmp_path)
    for name, file in (("PLATE", "plate.jpg"), ("SEEN", "plate-seen.jpg"), ("CAMERA", "camera.jpg")):
        monkeypatch.setattr(station, name, tmp_path / file)

    def photograph(path):
        cv2.imwrite(str(path), np.full((8, 8, 3), 200, np.uint8))
        return cv2.imread(str(path))

    def know(path, gray):
        cv2.imwrite(str(path), np.full((8, 8, 3), gray, np.uint8))
        camera.save(path.with_suffix(".json"))

    monkeypatch.setattr(station, "photograph", photograph)
    return tmp_path, know, camera


def test_scratches_of_a_later_photo_help_when_the_first_ones_do_not(plate, monkeypatch):
    folder, know, camera = plate
    know(station.PLATE, 10)
    know(station.SEEN, 90)

    def from_known(photo, known, old):
        if known.mean() < 50:
            raise ValueError("too few scratches")
        return camera, 0.2

    monkeypatch.setattr(bed, "calibrate_from_known", from_known)
    before = station.PLATE.read_bytes(), station.SEEN.read_bytes()
    assert station.calibrate()["by"] == "scratches seen later"
    assert (station.PLATE.read_bytes(), station.SEEN.read_bytes()) == before      # neither is replaced by this photo


def test_edges_are_not_believed_with_a_notebook_on_the_plate(plate, monkeypatch):
    from writemachine import seeing
    folder, know, camera = plate
    monkeypatch.setattr(bed, "calibrate_from_plate", lambda photo: (camera, 0.1))
    monkeypatch.setattr(seeing, "look", lambda photo, camera: {"sees": "page"})
    with pytest.raises(ValueError, match="take everything off the plate"):
        station.calibrate()
    assert not station.PLATE.exists()
    monkeypatch.setattr(seeing, "look", lambda photo, camera: {"sees": "empty"})
    assert station.calibrate()["by"] == "edges"
    assert station.PLATE.exists()


def test_a_frame_that_is_not_square_is_made_up_for(board):
    pen = station.Pen(dx=-11, dy=20, skew=[-0.004, 0.004, 0.0085, 0.0])
    places = np.array([[60.0, 30.0], [200.0, 180.0]])
    assert np.allclose(pen.tip(pen.sent(places)), places)
    assert pen.sent([[30.0, 110.0]])[0, 1] == pytest.approx(110 - 20 + 0.85)      # it came out higher there, so it is sent lower
    box, machine = station.reach(pen), station.plotter()
    for x in (box["min_x"], box["max_x"]):
        for y in (box["min_y"], box["max_y"]):
            sent = pen.sent([x, y])
            assert station.WRITE_X_MIN - 0.02 <= sent[0] <= machine.x_max + 0.02 and -0.02 <= sent[1] <= machine.y_max + 0.02


def test_a_page_touched_twice_may_lie_lower_on_one_side():
    corners = [[58, 23], [189, 23], [189, 219], [58, 219]]
    assert np.allclose(station.level(corners, [(100, 150, 1.0)])[:, 2], 1.0)
    left, right = station.level(corners, [(96, 168, 0.3), (154, 168, 1.3)])[:2]
    assert left[2] < 0.1 and right[2] > 1.6
    assert -0.7 <= left[2] and right[2] <= 2.3                                     # never far past what was touched


def test_a_page_touched_in_four_places_may_arch(tmp_path, monkeypatch):
    asked = []

    def inkplot(*ask, patience=0):
        asked.append(ask)
        (tmp_path / "page.json").write_text(json.dumps({"height_mm": 5, "corners_mm": [[58, 23], [189, 23], [189, 219], [58, 219]]}))
        (tmp_path / "job.gcode").write_text(PAGE)
        (tmp_path / "report.json").write_text(json.dumps({"words": 40, "words_read": 30}))

    monkeypatch.setattr(station, "_inkplot", inkplot)
    touches = [(64, 60, 5.8), (64, 150, 5.6), (150, 205, 3.4), (180, 20, 3.7)]
    station.prepare(tmp_path / "t.txt", tmp_path, photo_path=tmp_path / "bed.jpg", touches=touches)
    plan = asked[-1]
    assert "--height" not in plan
    assert [plan[i + 1] for i, word in enumerate(plan) if word == "--touch"] == ["64.00,60.00,5.80", "64.00,150.00,5.60", "150.00,205.00,3.40", "180.00,20.00,3.70"]


def test_the_pen_crosses_the_straps_high_up():
    page = ["M73 P0 R12 C1 D1", "G90", "G1 Z8.48 F600", "G0 X77.02 Y3.695 F6000", "G1 X78 Y3 Z4 F900", "M400"]
    lines = station._over_the_straps(page)
    across = lines.index("G0 X77.02 Y3.695 F6000")
    assert lines[across - 1] == f"G1 Z{station.PARK_Z:.2f} F600", "it goes over before it comes down"
    assert lines[across + 1:] == page
    assert station._over_the_straps(["G90", "M400"]) == ["G90", "M400"]
    pen = station.Pen(dx=-11, dy=20)
    first = [l for l in station._over_the_straps(station.test_program(2.0, 100, 100, pen)) if l != "G90"]
    assert first[0] == f"G1 Z{station.PARK_Z:.2f} F600" and first[1].startswith("G0 X")


def test_a_sheet_begins_where_the_one_before_it_ended(monkeypatch, tmp_path):
    asked = []

    def plan(command, folder, photo, height, touches, *ask, felt=False):
        asked.append("--no-check" in ask)
        return {"words_before": 40 if asked[-1] else 43}

    monkeypatch.setattr(station, "_plan", plan)
    page = lambda after: station.prepare_document(tmp_path / "d.json", tmp_path, 2, photo_path=tmp_path / "bed.jpg", after=after)
    assert page(None)["words_before"] == 43 and asked == [False]
    assert page({"words_through": 43})["words_before"] == 43 and asked == [False, False]
    assert page({"words_through": 40})["words_before"] == 40 and asked[2:] == [False, True]    # the words can be read again now
    assert page({"words_through": 40, "unchecked": True})["words_before"] == 40 and asked[4:] == [True]
    with pytest.raises(ValueError, match="paper like the last"):
        page({"words_through": 12})


def test_a_pulled_cable_ends_the_daemon_so_that_a_new_one_can_start(board, monkeypatch):
    def write(data):
        raise OSError(6, "Device not configured")

    assert daemon.ask({"do": "status"})
    monkeypatch.setattr(board, "write", write)
    with pytest.raises(legacy.PlotterError, match="unplugged"):
        station.send("M503")
    assert not daemon.SOCKET.exists()
    with pytest.raises(legacy.PlotterError, match="not running"):
        daemon.ask({"do": "status"})


def test_a_spoilt_photo_of_the_plate_is_not_passed_over(plate):
    folder, know, camera = plate
    camera.save(station.CAMERA)
    cv2.imwrite(str(station.VIEW), np.full((8, 8, 3), 200, np.uint8))
    with pytest.raises(ValueError, match="calibrate"):
        station.follow_phone(np.full((40, 30, 3), 200, np.uint8))


def test_writing_on_a_strap_is_refused(tmp_path):
    """The word "газу" was planned 3 mm on to the right strap, on a sheet that lay a little turned."""
    page = {"bands_mm": [[55.76, 64.02], [204.16, 212.21]], "corners_mm": [[53.22, 27.57], [218, 32.42], [210.33, 207.19], [47.71, 202.98]]}
    (tmp_path / "page.json").write_text(json.dumps(page))

    def write(*ends):
        (tmp_path / "strokes.json").write_text(json.dumps({"words": [{"text": "x", "strokes": [[[90, y, 5], [x, y, 5]]]} for x, y in ends]}))
        return station.under_straps(tmp_path)

    assert write((209.2, 63)) == pytest.approx(3, abs=0.1)
    assert write((202.5, 63), (195, 180)) == 0
    assert write((60, 100)) > 3                                         # and on the left one
    (tmp_path / "page.json").write_text(json.dumps({**page, "bands_mm": []}))
    assert write((209.2, 63)) == 0


def test_a_plan_that_ends_on_a_strap_is_not_written(tmp_path, monkeypatch):
    def inkplot(*ask, patience=0):
        (tmp_path / "page.json").write_text(json.dumps({"height_mm": 5, "bands_mm": [[200, 208]], "corners_mm": [[50, 20], [210, 20], [210, 200], [50, 200]]}))
        (tmp_path / "strokes.json").write_text(json.dumps({"words": [{"text": "x", "strokes": [[[90, 50, 5], [203, 50, 5]]]}]}))
        (tmp_path / "job.gcode").write_text(PAGE)
        (tmp_path / "report.json").write_text(json.dumps({"words": 40, "words_read": 30}))

    monkeypatch.setattr(station, "_inkplot", inkplot)
    monkeypatch.setattr(station, "PEN", tmp_path / "pen.json")
    with pytest.raises(ValueError, match="3.0 mm on to a strap"):
        station.prepare(tmp_path / "t.txt", tmp_path, photo_path=tmp_path / "bed.jpg")
