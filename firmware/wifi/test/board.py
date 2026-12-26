"""The ESP8266's code against the plotter's real firmware in simavr: a page over Wi-Fi, a stop in the middle, another page.
Run ../../test/board.sh first, it builds the emulator:  python board.py <work folder of board.sh>"""
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from writemachine import carry_on, daemon, wireless  # noqa: E402

work, short = Path(sys.argv[1]), Path(tempfile.mkdtemp())
daemon.SOCKET = short / "p.sock"                          # nothing here may touch the real plotter's files
host = short / "host"
subprocess.run(["c++", "-std=c++17", "-O1", "-pthread", f"-I{ROOT}/firmware/wifi/.pio/libdeps/esp8266/ArduinoJson/src",
                str(Path(__file__).with_name("host.cpp")), "-o", str(host)], check=True)
here, there = socket.socketpair()
board = subprocess.Popen([work / "board", work / "firmware.bin", work / "symbols.txt"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, pass_fds=[there.fileno()])
board.stdin.write(f"run 2500\nsend G28 Z\nsend G28 X\nsend G28 Y\ntalk {there.fileno()}\nat the end\n")
board.stdin.close()
with socket.socket() as free:
    free.bind(("127.0.0.1", 0))
    port = free.getsockname()[1]
esp = subprocess.Popen([host, str(port), str(here.fileno()), str(short / "page")], pass_fds=[here.fileno()], stdout=subprocess.DEVNULL)
there.close(); here.close()
plotter = wireless.WirelessPlotter("127.0.0.1", "0123456789abcdef", port)
plotter._ask({"do": "status"}, tries=20)


def say(*lines):
    return plotter.handle({"do": "send", "lines": list(lines)})["replies"]


def end():
    while (job := plotter.handle({"do": "status"})["job"])["state"] == "writing":
        time.sleep(0.1)
    return job


# Relative moves: a line done twice or not at all shows in where the pen ends.
steps = [(0.25 if i % 3 else 0.5, 0.125 * (i % 5)) for i in range(300)]
page = ["G90", "G1 Z9.5 F600", "G0 X60 Y40 F6000", "G91"] + [f"G1 X{x} Y{y} F1800" for x, y in steps] + ["G90"]
try:
    for go in ("to the end", "stopped", "to the end again"):
        plotter.handle({"do": "run", "lines": page, "pen_up": "G1 Z9.50 F600"})
        if go == "stopped":
            time.sleep(0.5)
            plotter.handle({"do": "stop"})
        job = end()
        say("G90", "M400")
        place = say("M114")[0][-1]
        print(f"{go}: {job['state']}, {job['repeats']} lines sent again, {place}")
        if go == "stopped":
            assert job["state"] == "stopped" and place.endswith("Z:9.50"), job
        else:
            assert job["state"] == "done" and place == f"X:{60 + sum(x for x, _ in steps):.2f} Y:{40 + sum(y for _, y in steps):.2f} Z:9.50", job
finally:
    esp.kill(); board.kill()
