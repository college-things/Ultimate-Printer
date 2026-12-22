"""Tuning how the writing looks.

Two parts. A judge that scores patches of ink for how much they look like the writer's real pages, and a
search that tries settings on scrap paper and keeps what the judge likes. The search asks for a trial,
the machine writes it and photographs it, and the score is told back; nothing here moves the machine.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage

from .profile import LIMITS, Profile, clamp


def features(patch: np.ndarray, pixels_per_mm: float, threshold: float = 0.3) -> np.ndarray:
    """What separates written ink from plotted ink, measured on a patch of flat ink (0 paper, 1 ink)."""
    ink = patch > threshold
    if ink.sum() < 30:
        return np.zeros(8)
    half = ndimage.distance_transform_edt(ink)
    ridge = ink & (ndimage.maximum_filter(half, size=3) == half)
    width = 2 * half[ridge] / pixels_per_mm
    strength = patch[ridge]
    # Stroke ends: a pen that lands moving leaves a taper; a pen dropped straight down leaves a round blob.
    neighbours = ndimage.convolve(ridge.astype(np.uint8), np.ones((3, 3)), mode="constant") - 1
    ends = ridge & (neighbours <= 1)
    end_width = 2 * half[ends] / pixels_per_mm if ends.any() else np.array([np.median(width)])
    edge = ndimage.sobel(patch, axis=0) ** 2 + ndimage.sobel(patch, axis=1) ** 2
    return np.array([
        np.median(width),
        np.std(width) / max(1e-6, np.mean(width)),           # how much the line's weight varies
        np.mean(strength),
        np.std(strength),                                    # how even the ink is
        np.median(end_width) / max(1e-6, np.median(width)),  # taper at stroke ends
        np.percentile(width, 95) / max(1e-6, np.median(width)),
        float(np.sqrt(edge[ink].mean())),                    # sharpness of the line's edge
        ink.mean(),
    ])


def patches(ink: np.ndarray, size: int = 240, minimum_ink: float = 0.02) -> list[np.ndarray]:
    """Squares of a page that carry writing."""
    out = []
    for y in range(0, ink.shape[0] - size + 1, size):
        for x in range(0, ink.shape[1] - size + 1, size):
            patch = ink[y:y + size, x:x + size]
            if (patch > 0.3).mean() >= minimum_ink:
                out.append(patch)
    return out


@dataclass
class Judge:
    """Logistic regression on the features above: the chance that a patch is from a real page."""
    mean: np.ndarray | None = None
    scale: np.ndarray | None = None
    weights: np.ndarray | None = None
    bias: float = 0.0

    def fit(self, real: list[np.ndarray], plotted: list[np.ndarray], pixels_per_mm: float, steps: int = 600, rate: float = 0.3,
            decay: float = 0.01) -> float:
        """Learns from patches of real and plotted pages. Returns accuracy on the patches it was given."""
        x = np.array([features(p, pixels_per_mm) for p in real + plotted])
        y = np.array([1.0] * len(real) + [0.0] * len(plotted))
        self.mean, self.scale = x.mean(axis=0), x.std(axis=0) + 1e-6
        z = (x - self.mean) / self.scale
        self.weights, self.bias = np.zeros(z.shape[1]), 0.0
        for _ in range(steps):
            p = 1 / (1 + np.exp(-(z @ self.weights + self.bias)))
            self.weights -= rate * (z.T @ (p - y) / len(y) + decay * self.weights)
            self.bias -= rate * float(np.mean(p - y))
        p = 1 / (1 + np.exp(-(z @ self.weights + self.bias)))
        return float(np.mean((p > 0.5) == (y > 0.5)))

    def score(self, page_patches: list[np.ndarray], pixels_per_mm: float) -> float:
        """Mean chance of being real, over a page's patches. 0.5 means the judge cannot tell."""
        if self.weights is None or not page_patches:
            return 0.5
        x = np.array([features(p, pixels_per_mm) for p in page_patches])
        z = (x - self.mean) / self.scale
        return float(np.mean(1 / (1 + np.exp(-(z @ self.weights + self.bias)))))


STYLE_KEYS = ["draw_speed", "corner_gain", "land_speed", "land_lead_mm", "lift_tail_mm", "follow_mm", "press_mm", "press_swing_mm"]


@dataclass
class Search:
    """A small evolution search over the style settings. Ask for a trial, write it, tell the score."""
    profile: Profile
    keys: list[str] = field(default_factory=lambda: list(STYLE_KEYS))
    spread: float = 0.12              # each trial moves a setting by about this share of its range
    seed: int = 1
    best_score: float = -np.inf
    trials: list[dict] = field(default_factory=list)

    def __post_init__(self):
        self.rng = np.random.default_rng(self.seed)
        self.best = {k: getattr(self.profile, k) for k in self.keys}

    def ask(self) -> dict[str, float]:
        if not self.trials:
            return dict(self.best)          # the first trial measures where things stand
        trial = {}
        for key in self.keys:
            low, high = LIMITS[key]
            trial[key] = clamp(key, self.best[key] + self.rng.normal(0, self.spread) * (high - low))
        return trial

    def tell(self, trial: dict[str, float], score: float) -> bool:
        """Records a trial. True if it is the best so far."""
        self.trials.append({"settings": trial, "score": score})
        improved = score > self.best_score
        if improved:
            self.best_score, self.best = score, dict(trial)
            self.spread = min(0.25, self.spread * 1.15)
        else:
            self.spread = max(0.02, self.spread * 0.92)
        return improved

    def commit(self, reason: str = "style search") -> dict:
        """Writes the best settings found into the profile, with a history entry."""
        return self.profile.change(reason, **self.best)
