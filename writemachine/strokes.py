"""Flat ink to pen strokes.

Inkwell's ink is a picture. A pen needs the path it would have followed: the centre of each line,
cut into strokes at the places a hand lifts, in the order a hand writes them.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage
from skimage.morphology import skeletonize

from .plan import PagePlan

NEIGHBOURS = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]


@dataclass
class Stroke:
    points: np.ndarray                 # (n, 2) page mm
    width: np.ndarray                  # (n,) ink width in mm at each point
    word: int = -1                     # index into the plan's words
    closed: bool = False
    is_mark: bool = False              # a dot, a comma, a diacritic: written after the letters it belongs to

    @property
    def length(self) -> float:
        if len(self.points) < 2:
            return 0.0
        return float(np.linalg.norm(np.diff(self.points, axis=0), axis=1).sum())

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        low, high = self.points.min(axis=0), self.points.max(axis=0)
        return float(low[0]), float(low[1]), float(high[0]), float(high[1])

    def reversed(self) -> "Stroke":
        return Stroke(self.points[::-1].copy(), self.width[::-1].copy(), self.word, self.closed, self.is_mark)


@dataclass
class _Edge:
    pixels: list[tuple[int, int]]      # (row, col), from node a to node b inclusive of both node pixels
    a: int
    b: int
    alive: bool = True


@dataclass
class _Graph:
    edges: list[_Edge] = field(default_factory=list)
    node_point: dict[int, tuple[float, float]] = field(default_factory=dict)
    node_degree: dict[int, int] = field(default_factory=dict)
    loops: list[list[tuple[int, int]]] = field(default_factory=list)


def _build_graph(skeleton: np.ndarray) -> _Graph:
    """Skeleton pixels to a graph: nodes where a line ends or lines meet, edges for the lines between."""
    h, w = skeleton.shape
    padded = np.pad(skeleton, 1)
    count = sum(padded[1 + dr:1 + dr + h, 1 + dc:1 + dc + w].astype(np.int16) for dr, dc in NEIGHBOURS)
    count = np.where(skeleton, count, 0)

    def around(r: int, c: int):
        for dr, dc in NEIGHBOURS:
            rr, cc = r + dr, c + dc
            if 0 <= rr < h and 0 <= cc < w and skeleton[rr, cc]:
                yield rr, cc

    # Pixels that touch each other at a meeting point form one node.
    junction = skeleton & (count >= 3)
    labels, n_junctions = ndimage.label(junction, structure=np.ones((3, 3)))
    node_of: dict[tuple[int, int], int] = {}
    graph = _Graph()
    if n_junctions:
        centres = ndimage.center_of_mass(junction, labels, range(1, n_junctions + 1))
        for index, centre in enumerate(centres):
            graph.node_point[index] = (float(centre[0]), float(centre[1]))
        for r, c in zip(*np.nonzero(junction)):
            node_of[(int(r), int(c))] = int(labels[r, c]) - 1
    next_node = n_junctions
    for r, c in zip(*np.nonzero(skeleton & (count <= 1))):
        node_of[(int(r), int(c))] = next_node
        graph.node_point[next_node] = (float(r), float(c))
        next_node += 1

    visited: set[tuple[int, int]] = set()
    seen_steps: set[tuple[tuple[int, int], tuple[int, int]]] = set()
    for start, node in list(node_of.items()):
        for step in around(*start):
            if (start, step) in seen_steps:
                continue
            if step in node_of:
                # Two different nodes side by side: a line of no length still joins them.
                if node_of[step] != node and (step, start) not in seen_steps:
                    graph.edges.append(_Edge([start, step], node, node_of[step]))
                seen_steps.add((start, step))
                seen_steps.add((step, start))
                continue
            path = [start, step]
            seen_steps.add((start, step))
            previous, current = start, step
            while current not in node_of:
                visited.add(current)
                following = [p for p in around(*current) if p != previous]
                # Prefer the pixel that is not also a neighbour of the previous one: no cutting corners back.
                onward = [p for p in following if p in node_of] or \
                         [p for p in following if p not in visited and max(abs(p[0] - previous[0]), abs(p[1] - previous[1])) > 1] or \
                         [p for p in following if p not in visited]
                if not onward:
                    break
                previous, current = current, onward[0]
                path.append(current)
            if current in node_of:
                seen_steps.add((current, path[-2]))
                graph.edges.append(_Edge(path, node, node_of[current]))
            else:
                # Ran out without reaching a node: treat the last pixel as an end.
                node_of[current] = next_node
                graph.node_point[next_node] = (float(current[0]), float(current[1]))
                graph.edges.append(_Edge(path, node, next_node))
                next_node += 1

    # Rings with no end and no meeting point, such as a lone «о».
    remaining = skeleton.copy()
    for edge in graph.edges:
        for r, c in edge.pixels:
            remaining[r, c] = False
    for r, c in node_of:
        remaining[r, c] = False
    ring_labels, n_rings = ndimage.label(remaining, structure=np.ones((3, 3)))
    for index in range(1, n_rings + 1):
        pixels = [tuple(map(int, p)) for p in zip(*np.nonzero(ring_labels == index))]
        if len(pixels) < 4:
            continue
        member = set(pixels)
        start = min(pixels)
        path, previous, current = [start], None, start
        while True:
            options = [(current[0] + dr, current[1] + dc) for dr, dc in NEIGHBOURS]
            options = [p for p in options if p in member and p != previous and p not in path[1:]]
            options.sort(key=lambda p: abs(p[0] - current[0]) + abs(p[1] - current[1]))
            onward = [p for p in options if p != start or len(path) > 2]
            if not onward or onward[0] == start:
                break
            previous, current = current, onward[0]
            path.append(current)
        graph.loops.append(path)

    for edge in graph.edges:
        graph.node_degree[edge.a] = graph.node_degree.get(edge.a, 0) + 1
        graph.node_degree[edge.b] = graph.node_degree.get(edge.b, 0) + 1
    return graph


def _prune_spurs(skeleton: np.ndarray, half_width: np.ndarray, factor: float) -> np.ndarray:
    """Thinning leaves short whiskers at the corners of thick lines. A whisker is shorter than the line is wide."""
    skeleton = skeleton.copy()
    for _ in range(3):
        graph = _build_graph(skeleton)
        removed = False
        for edge in graph.edges:
            da, db = graph.node_degree.get(edge.a, 0), graph.node_degree.get(edge.b, 0)
            if (da == 1) == (db == 1):
                continue
            junction_pixel = edge.pixels[-1] if da == 1 else edge.pixels[0]
            limit = factor * 2 * float(half_width[junction_pixel])
            if len(edge.pixels) - 1 < limit:
                body = edge.pixels[:-1] if da == 1 else edge.pixels[1:]
                for r, c in body:
                    skeleton[r, c] = False
                removed = True
        if not removed:
            break
        skeleton = skeletonize(skeleton)
    return skeleton


def _direction(pixels: list[tuple[int, int]], from_start: bool, reach: int) -> np.ndarray:
    """Which way a line leaves its end, looking a few pixels along it so pixel steps do not decide."""
    if from_start:
        a, b = pixels[0], pixels[min(reach, len(pixels) - 1)]
    else:
        a, b = pixels[-1], pixels[max(0, len(pixels) - 1 - reach)]
    d = np.array([b[0] - a[0], b[1] - a[1]], dtype=float)
    n = np.linalg.norm(d)
    return d / n if n > 0 else d


def _merge_close_junctions(graph: _Graph, limit: float) -> None:
    """Two thick lines crossing thin down to two meeting points with a short bridge between them.
    It was one crossing, so the bridge goes and its two ends become one point."""
    parent = {node: node for node in graph.node_point}

    def find(node: int) -> int:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for edge in graph.edges:
        if edge.a != edge.b and graph.node_degree.get(edge.a, 0) >= 3 and graph.node_degree.get(edge.b, 0) >= 3 \
                and len(edge.pixels) - 1 <= limit:
            edge.alive = False
            parent[find(edge.a)] = find(edge.b)
    groups: dict[int, list[int]] = {}
    for node in graph.node_point:
        groups.setdefault(find(node), []).append(node)
    for root, members in groups.items():
        if len(members) > 1:
            graph.node_point[root] = tuple(np.mean([graph.node_point[m] for m in members], axis=0))
    graph.edges = [e for e in graph.edges if e.alive]
    for edge in graph.edges:
        edge.a, edge.b = find(edge.a), find(edge.b)


def _trace(graph: _Graph, reach: int, straight_degrees: float) -> list[tuple[list[tuple[float, float]], bool]]:
    """Joins lines through each meeting point the way a pen would run: straight on where it can."""
    # An end of an edge is (edge index, 0 for its start or 1 for its end).
    at_node: dict[int, list[tuple[int, int]]] = {}
    for index, edge in enumerate(graph.edges):
        at_node.setdefault(edge.a, []).append((index, 0))
        at_node.setdefault(edge.b, []).append((index, 1))
    partner: dict[tuple[int, int], tuple[int, int]] = {}
    for node, ends in at_node.items():
        if len(ends) < 2:
            continue
        leaving = {end: _direction(graph.edges[end[0]].pixels, end[1] == 0, reach) for end in ends}
        pairs = []
        for i in range(len(ends)):
            for j in range(i + 1, len(ends)):
                if ends[i][0] == ends[j][0] and len(graph.edges[ends[i][0]].pixels) < 3 * reach:
                    continue  # a tiny loop is not a pen running straight through
                turn = np.degrees(np.arccos(np.clip(-np.dot(leaving[ends[i]], leaving[ends[j]]), -1, 1)))
                pairs.append((turn, ends[i], ends[j]))
        pairs.sort(key=lambda p: p[0])
        free = set(ends)
        for turn, a, b in pairs:
            if turn > straight_degrees:
                break
            if a in free and b in free:
                partner[a], partner[b] = b, a
                free -= {a, b}
        # Exactly two lines left at a corner: the pen turned sharply there without lifting.
        if len(free) == 2:
            a, b = tuple(free)
            if a[0] != b[0]:
                partner[a], partner[b] = b, a

    used: set[int] = set()
    paths: list[tuple[list[tuple[float, float]], bool]] = []

    def oriented(index: int, entering_end: int) -> list[tuple[float, float]]:
        edge = graph.edges[index]
        pixels = [(float(r), float(c)) for r, c in edge.pixels]
        # Ends are drawn to the meeting point's centre, so joined lines share one exact point.
        pixels[0], pixels[-1] = graph.node_point[edge.a], graph.node_point[edge.b]
        return pixels if entering_end == 0 else pixels[::-1]

    def walk(index: int, entering_end: int) -> tuple[list[tuple[float, float]], bool]:
        path: list[tuple[float, float]] = []
        closed = False
        while True:
            used.add(index)
            piece = oriented(index, entering_end)
            path.extend(piece if not path else piece[1:])
            onward = partner.get((index, 1 - entering_end))
            if onward is None:
                break
            if onward[0] in used:
                closed = onward[0] == start_index
                break
            index, entering_end = onward
        return path, closed

    # Start from ends that nothing leads into, then pick up what is left (closed runs).
    for index in range(len(graph.edges)):
        for end in (0, 1):
            if index not in used and (index, end) not in partner:
                start_index = index
                paths.append(walk(index, end))
    for index in range(len(graph.edges)):
        if index not in used:
            start_index = index
            paths.append(walk(index, 0))
    for loop in graph.loops:
        paths.append(([(float(r), float(c)) for r, c in loop] + [(float(loop[0][0]), float(loop[0][1]))], True))
    return paths


def _smooth(points: np.ndarray, sigma: float, closed: bool) -> np.ndarray:
    """Pixel steps become a smooth line. The ends stay where they are."""
    if len(points) < 5 or sigma <= 0:
        return points
    mode = "wrap" if closed else "nearest"
    smoothed = ndimage.gaussian_filter1d(points, sigma=sigma, axis=0, mode=mode)
    if not closed:
        # Near an end the filter pulls the line inwards; fade back to the true points there.
        n = len(points)
        distance = np.minimum(np.arange(n), np.arange(n)[::-1]).astype(float)
        blend = np.clip(distance / (2 * sigma), 0, 1)[:, None]
        smoothed = points * (1 - blend) + smoothed * blend
    return smoothed


def _simplify(points: np.ndarray, tolerance: float) -> np.ndarray:
    """Douglas-Peucker: drops points a straight segment already covers. Returns the indices kept."""
    keep = np.zeros(len(points), dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        if b <= a + 1:
            continue
        segment = points[b] - points[a]
        length = np.linalg.norm(segment)
        offsets = points[a + 1:b] - points[a]
        if length == 0:
            distance = np.linalg.norm(offsets, axis=1)
        else:
            distance = np.abs(segment[0] * offsets[:, 1] - segment[1] * offsets[:, 0]) / length
        worst = int(np.argmax(distance))
        if distance[worst] > tolerance:
            keep[a + 1 + worst] = True
            stack.append((a, a + 1 + worst))
            stack.append((a + 1 + worst, b))
    return np.nonzero(keep)[0]


def _order_word(strokes: list[Stroke], x_height: float) -> list[Stroke]:
    """Letters left to right. A dot or an accent waits until the line under it is finished."""
    main = sorted((s for s in strokes if not s.is_mark), key=lambda s: s.bounds[0])
    marks = sorted((s for s in strokes if s.is_mark), key=lambda s: s.bounds[0])
    if not main:
        return marks
    ordered: list[tuple[float, int, Stroke]] = [(float(i), 0, s) for i, s in enumerate(main)]
    for mark in marks:
        x0, _, x1, _ = mark.bounds
        centre = (x0 + x1) / 2
        after = -0.5
        for i, s in enumerate(main):
            if s.bounds[0] <= centre + x_height * 0.3:
                after = float(i)
        ordered.append((after + 0.5, 1, mark))
    ordered.sort(key=lambda item: (item[0], item[1], item[2].bounds[0]))
    return [s for _, _, s in ordered]


def _orient(stroke: Stroke, line_width: float) -> Stroke:
    """A hand writes left to right, and draws an upright line from the top."""
    points = stroke.points
    if stroke.closed and len(points) > 3:
        # Start a ring at its top, as «о» is written.
        body = points[:-1]
        top = int(np.argmin(body[:, 1]))
        body = np.roll(body, -top, axis=0)
        width = np.roll(stroke.width[:-1], -top)
        stroke = Stroke(np.vstack([body, body[:1]]), np.append(width, width[0]), stroke.word, True, stroke.is_mark)
        # Rings run anticlockwise on the page (y points down, so the signed area is positive).
        p = stroke.points
        area = float(np.sum(p[:-1, 0] * p[1:, 1] - p[1:, 0] * p[:-1, 1]))
        return stroke if area < 0 else stroke.reversed()
    first, last = points[0], points[-1]
    if abs(first[0] - last[0]) > 2 * line_width:
        return stroke if first[0] <= last[0] else stroke.reversed()
    return stroke if first[1] <= last[1] else stroke.reversed()


def extract(plan: PagePlan, threshold: float = 0.5, smooth_mm: float = 0.06, tolerance_mm: float = 0.02,
            straight_degrees: float = 55.0, spur_factor: float = 1.3, fill_factor: float = 0.85) -> list[Stroke]:
    """All strokes of a page, in writing order.

    The defaults were chosen on a real Inkwell page by redrawing the strokes with a 0.42 mm pen and having
    Inkwell's recogniser read every word again: a higher threshold keeps the gaps inside letters open, less
    smoothing keeps their corners, and going round filled loops keeps their weight.
    """
    ppmm = plan.pixels_per_mm
    ink = ndimage.gaussian_filter(plan.ink, 0.6) > threshold
    # Specks of a pixel or two are noise from scaling, not something a pen would write.
    labels, n = ndimage.label(ink, structure=np.ones((3, 3)))
    if n:
        sizes = ndimage.sum(ink, labels, range(1, n + 1))
        ink = np.isin(labels, 1 + np.nonzero(sizes >= 6)[0])
    half_width = ndimage.distance_transform_edt(ink)
    darkness = ndimage.maximum_filter(ndimage.gaussian_filter(plan.ink, 0.8), size=3)
    # Where the ink is far wider than one line, the hand went round a tight loop that filled in. A single
    # centre line would leave it thin, so the middle is opened up and the pen goes round it again.
    # The usual width is measured on this page's own ink: Inkwell scales letters, and their lines with them, so the
    # hand's stored width can be too small. Too small a width opens up plain lines, and the pen draws them twice.
    centre = skeletonize(ink)
    line_mm = max(plan.stroke_mm, 2 * float(np.median(half_width[centre])) / ppmm if centre.any() else 0.0)
    core = half_width > max(fill_factor * line_mm * ppmm, 3.0)
    traced = ink & ~core
    half_width = np.minimum(half_width, ndimage.distance_transform_edt(traced) + 0.5 * core.any())
    skeleton = _prune_spurs(skeletonize(traced), np.maximum(half_width, 0.5), spur_factor)
    graph = _build_graph(skeleton)
    reach = max(3, int(round(line_mm * ppmm * 1.4)))
    _merge_close_junctions(graph, limit=line_mm * ppmm * 1.6)

    x_height = float(np.median([w.height for w in plan.words])) * 0.5 if plan.words else 3.0
    strokes: list[Stroke] = []
    covered = np.zeros_like(ink)
    for path, closed in _trace(graph, reach, straight_degrees):
        pixels = np.array(path, dtype=float)
        rows = np.clip(np.round(pixels[:, 0]).astype(int), 0, ink.shape[0] - 1)
        cols = np.clip(np.round(pixels[:, 1]).astype(int), 0, ink.shape[1] - 1)
        covered[rows, cols] = True
        # A light line and a thin line are the same thing to a pen: less pressure. So the recorded width is the
        # ink's width times how dark it is there.
        width_px = 2 * ndimage.gaussian_filter1d(np.maximum(half_width[rows, cols], 0.5) * np.clip(darkness[rows, cols], 0.25, 1.0), 2.0, mode="nearest")
        smoothed = _smooth(pixels, smooth_mm * ppmm, closed)
        kept = _simplify(smoothed, tolerance_mm * ppmm)
        points_mm = smoothed[kept][:, ::-1] / ppmm          # (row, col) to (x, y)
        strokes.append(Stroke(points_mm, width_px[kept] / ppmm, closed=closed))

    # Blobs too small to have a centre line: full stops, the dots of «і».
    blob_labels, n_blobs = ndimage.label(ink, structure=np.ones((3, 3)))
    if n_blobs:
        touched = set(np.unique(blob_labels[covered])) - {0}
        centres = ndimage.center_of_mass(ink, blob_labels, range(1, n_blobs + 1))
        areas = ndimage.sum(ink, blob_labels, range(1, n_blobs + 1))
        for index, (centre, area) in enumerate(zip(centres, areas), start=1):
            if index in touched:
                continue
            diameter = 2 * np.sqrt(area / np.pi) / ppmm
            x, y = centre[1] / ppmm, centre[0] / ppmm
            # A dot is a short touch with the smallest drag, not a pen held still.
            drag = max(0.08, diameter * 0.25)
            strokes.append(Stroke(np.array([[x - drag / 2, y - drag / 4], [x + drag / 2, y + drag / 4]]),
                                  np.array([diameter, diameter]), is_mark=True))

    for stroke in strokes:
        x0, y0, x1, y1 = stroke.bounds
        if not stroke.is_mark:
            stroke.is_mark = max(x1 - x0, y1 - y0) < x_height * 0.45 and stroke.length < x_height * 0.9

    # Each stroke belongs to the word whose drawing it lies in.
    if plan.words:
        for stroke in strokes:
            centre = stroke.points.mean(axis=0)
            stroke.word = int(np.argmin([w.distance(centre[0], centre[1]) for w in plan.words]))
    strokes = [_orient(s, line_mm) for s in strokes]

    ordered: list[Stroke] = []
    for word in sorted({s.word for s in strokes}):
        ordered.extend(_order_word([s for s in strokes if s.word == word], x_height))
    return ordered


def summary(strokes: list[Stroke]) -> dict:
    lengths = np.array([s.length for s in strokes]) if strokes else np.zeros(0)
    return {
        "strokes": len(strokes),
        "marks": int(sum(s.is_mark for s in strokes)),
        "ink_mm": float(lengths.sum()),
        "points": int(sum(len(s.points) for s in strokes)),
        "words": len({s.word for s in strokes}),
    }
