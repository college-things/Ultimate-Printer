"""Move lists for planner_test."""
import math
import random
import sys

kind = sys.argv[1]
rng = random.Random(3)
rows = [(50, 50, 1, 40)]
if kind == "square":
    rows += [(90, 50, 1, 60), (90, 90, 1, 60), (50, 90, 1, 60), (50, 50, 1, 60)]
elif kind == "curve":                       # a 10 mm circle in 0.2 mm pieces
    rows[0] = (60, 50, 1, 40)
    rows += [(50 + 10 * math.cos(a / 50), 50 + 10 * math.sin(a / 50), 1, 40) for a in range(1, 315)]
elif kind == "writing":                     # letter-sized loops with pen lifts, 0.25 mm pieces
    x = 20.0
    for letter in range(60):
        rows.append((x, 60, 1.5, 100))
        rows.append((x, 60, 0.25, 5))
        for k in range(1, 40):
            a = k / 40 * 2 * math.pi
            rows.append((x + k * 0.05 + 0.9 * math.sin(a), 60 + 1.6 * (1 - math.cos(a)) * (1 + 0.2 * math.sin(3 * a)), 0.25, 40))
        rows.append((rows[-1][0], rows[-1][1], 1.5, 5))
        x += 3
elif kind == "slope":                       # a wavy line over a page that rises 2 mm
    rows += [(50 + k * 0.25, 50 + 2 * math.sin(k / 8), 1 + 2 * k / 400, 40) for k in range(1, 401)]
elif kind == "lifts":                       # the fastest lifts M203 allows
    rows += [(50, 50, 12 if k % 2 else 8, 15) for k in range(1, 61)]
else:
    for _ in range(3000):
        x, y, z, _f = rows[-1]
        if rng.random() < 0.05:
            rows.append((x, y, rng.uniform(0, 5), 5))
        else:
            r = rng.choice([0.01, 0.1, 0.5, 5, 40])
            rows.append((min(230, max(1, x + rng.uniform(-r, r))), min(190, max(1, y + rng.uniform(-r, r))), z, rng.uniform(1, 120)))
for row in rows:
    print("%.3f %.3f %.3f %.1f" % row)
