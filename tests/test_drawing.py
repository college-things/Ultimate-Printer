import numpy as np

from writemachine import drawing, station


def landscape():
    """A blue sky with one white cloud over a green field that is darker on the right."""
    image = np.zeros((200, 300, 3), np.uint8)
    image[:120] = (230, 120, 60)
    image[40:70, 60:130] = (250, 250, 250)
    image[120:, :150] = (30, 190, 120)
    image[120:, 150:] = (15, 80, 45)
    return image


def test_a_cloud_stays_white_and_the_dark_side_gets_more_lines():
    lines, size = drawing.strokes(landscape(), 90)
    points = np.vstack([line[:-1] + (line[1:] - line[:-1]) * t for line in lines for t in np.linspace(0, 1, 40)[:, None, None]])
    assert points.min() >= 0 and (points.max(axis=0) <= np.array(size) + 0.1).all()
    def inside(a, b, c, d):
        return ((points > [a, b]) & (points < [c, d])).all(axis=1).sum()
    assert inside(21, 14, 36, 19) == 0                    # the middle of the cloud
    assert inside(50, 14, 65, 19) > 0                     # the sky beside it
    ground = [sum(np.hypot(*np.diff(line, axis=0).T).sum() for line in lines if a < line[:, 0].mean() < b and 38 < line[:, 1].mean() < 50) for a, b in ((0, 45), (45, 90))]
    assert ground[1] > 1.5 * ground[0]


def test_a_drawing_is_a_program_the_machine_takes(tmp_path):
    lines, _ = drawing.strokes(landscape(), 90)
    pen = station.Pen(dx=-11, dy=20, z_offset=3.5, skew=[0, 0, 0.005, 0])
    corners = [[58, 23], [189, 24], [188, 219], [57, 218]]
    code = drawing.program(lines, corners, (6, 12), station.level(corners, [(90, 150, 0.4), (150, 150, 1.2)]), pen)
    (tmp_path / "job.gcode").write_text("\n".join(code))
    assert station.check(tmp_path / "job.gcode") == code
    # Between two lines the pen is off the paper, and it never presses deeper than the springs give.
    high = [float(l.split("Z")[1].split()[0]) for l in code if "Z" in l]
    assert min(high) > pen.z_offset - pen.press_mm - 1
    for before, line in zip(code, code[1:]):
        if line.startswith("G0"):
            assert float(before.split("Z")[1].split()[0]) > pen.z_offset + 0.5
