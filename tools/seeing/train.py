"""Trains the small network behind `writemachine.seeing` on made-up scenes and writes it as ONNX.

    python train.py --beds beds --hands hands_train.npz --use bed,x110,before --steps 9000 --out seeing.onnx

`beds` holds one npz for each photo of the empty bed: `image`, the bed view at 3 px/mm, and `labels`. Photos stay
outside the repository. `hands` holds cut-out hands with alpha; those used were cut from Open Images V5 photos (images
listed as CC BY 2.0, annotations by Google CC BY 4.0) and are not in the repository either. Needs torch and onnx, which
the plotter's own program does not. --start goes on from an earlier run, which is quicker:

    python train.py ... --steps 4500 --rate 2e-3 --start seeing.pt --out better.onnx
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

import cv2
import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

import scenes

N = scenes.SIZE
K = 1.5                                                 # px/mm at which training scenes are drawn


def prepare(view: np.ndarray) -> np.ndarray:
    """The network's input from a bed view at 1 px/mm. `writemachine.seeing` does exactly the same."""
    x = view.astype(np.float32) / 255
    x = x * min(12.0, 0.45 / max(1e-3, float(x.mean())))
    y, w = np.mgrid[:N, :N].astype(np.float32) / N - 0.5
    return np.concatenate([np.clip(x, 0, 3) - 0.45, w[..., None], y[..., None]], axis=-1).transpose(2, 0, 1)


class Block(nn.Module):
    def __init__(self, a: int, b: int, stride: int = 1, dilation: int = 1):
        super().__init__()
        self.way = nn.Sequential(
            nn.Conv2d(a, a, 3, stride, dilation, dilation, groups=a, bias=False), nn.BatchNorm2d(a), nn.Conv2d(a, b, 1, bias=False), nn.BatchNorm2d(b), nn.ReLU(True),
            nn.Conv2d(b, b, 3, 1, 1, groups=b, bias=False), nn.BatchNorm2d(b), nn.Conv2d(b, b, 1, bias=False), nn.BatchNorm2d(b))
        self.short = nn.Identity() if a == b and stride == 1 else nn.Sequential(nn.Conv2d(a, b, 1, stride, bias=False), nn.BatchNorm2d(b))

    def forward(self, x):
        return F.relu(self.way(x) + self.short(x))


class Net(nn.Module):
    """Six classes for each square millimetre, and the page's full extent under whatever covers it."""

    def __init__(self, c=(24, 40, 72, 120, 160)):
        super().__init__()
        self.stem = nn.Sequential(nn.Conv2d(5, c[0], 5, 2, 2, bias=False), nn.BatchNorm2d(c[0]), nn.ReLU(True),
                                  nn.Conv2d(c[0], c[0], 3, 1, 1, bias=False), nn.BatchNorm2d(c[0]), nn.ReLU(True))
        self.down = nn.ModuleList([nn.Sequential(Block(a, b, 2), Block(b, b)) for a, b in zip(c, c[1:])])
        self.deep = nn.Sequential(Block(c[-1], c[-1], dilation=2), Block(c[-1], c[-1], dilation=4), Block(c[-1], c[-1]))
        self.side = nn.ModuleList([nn.Conv2d(b, a, 1) for a, b in zip(c, c[1:])])
        self.up = nn.ModuleList([Block(a, a) for a in c[:-1]])
        self.end = nn.Sequential(nn.Conv2d(c[0], 32, 3, 1, 1, bias=False), nn.BatchNorm2d(32), nn.ReLU(True), nn.Conv2d(32, 7, 1))

    def forward(self, x):
        x = self.stem(x)
        kept = []
        for step in self.down:
            kept.append(x)
            x = step(x)
        x = self.deep(x)
        for i in reversed(range(len(kept))):
            x = self.up[i](F.interpolate(self.side[i](x), scale_factor=2.0, mode="nearest") + kept[i])
        return F.interpolate(self.end(x), scale_factor=2.0, mode="bilinear", align_corners=False)


class Endless(torch.utils.data.IterableDataset):
    def __init__(self, beds, hands, seed):
        self.beds, self.hands, self.seed = beds, hands, seed

    def __iter__(self):
        cv2.setNumThreads(1)
        info = torch.utils.data.get_worker_info()
        rng = np.random.default_rng([self.seed, info.id if info else 0])
        beds = [dict(np.load(p)) for p in self.beds]
        beds += [scenes.drawn_bed(rng) for _ in range(max(1, len(beds) // 5))]
        packed = np.load(self.hands)
        hands = [packed[k] for k in packed.files]
        # Drawing a scene takes long, lighting it does not: each is used about four times, never in the same light.
        kept = [scenes.make(rng, beds, hands, K, raw=True) for _ in range(14)]
        while True:
            i = int(rng.integers(len(kept)))
            if rng.random() < 0.25:
                kept[i] = scenes.make(rng, beds, hands, K, raw=True)
            yield sample(rng, kept[i])


def sample(rng, scene):
    # The phone may have been nudged since its map was made: a little shift, turn and scale.
    a, s = np.radians(rng.normal(0, 1.0)), rng.normal(1, 0.012)
    shift = rng.normal(0, 3.5, 2) * K
    big = int(N * K)
    c, mid = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]]) * s, big / 2
    m = np.column_stack([c, mid - c @ [mid, mid] + shift]).astype(np.float32)
    image = scenes.expose(rng, scene.image, K, scene.truth["sees"] == "dark", False)
    image = cv2.warpAffine(image, m, (big, big), flags=cv2.INTER_LINEAR)
    labels, whole = (cv2.resize(cv2.warpAffine(a, m, (big, big), flags=cv2.INTER_NEAREST), (N, N), interpolation=cv2.INTER_NEAREST)
                     for a in (scene.labels, scene.whole))
    view = cv2.resize(image, (N, N), interpolation=cv2.INTER_AREA)
    labels = labels.astype(np.int64)
    if scene.truth["sees"] == "dark":                   # nothing can be learnt from what cannot be seen
        labels[:] = 255
        whole = np.full_like(whole, 255)
    return torch.from_numpy(prepare(view)), torch.from_numpy(labels), torch.from_numpy(whole.astype(np.int64))


def loss_of(out, labels, whole, weights):
    classes, page = out[:, :6], out[:, 6]
    known = labels != 255
    if not known.any():
        return out.sum() * 0
    ce = F.cross_entropy(classes, labels, weight=weights, ignore_index=255)
    p = classes.softmax(1)
    dice = 0
    for c in (scenes.PAGE, scenes.HAND, scenes.STRAP):
        t = (labels == c).float()
        q = p[:, c] * known
        dice = dice + 1 - (2 * (q * t).sum() + 50) / (q.sum() + t.sum() + 50)
    seen = whole != 255
    bce = F.binary_cross_entropy_with_logits(page[seen], whole[seen].float())
    return ce + 0.5 * dice + bce


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--beds", default="beds"); p.add_argument("--use", required=True); p.add_argument("--hands", required=True)
    p.add_argument("--steps", type=int, default=9000); p.add_argument("--batch", type=int, default=32)
    p.add_argument("--workers", type=int, default=8); p.add_argument("--seed", type=int, default=1); p.add_argument("--out", default="seeing.onnx")
    p.add_argument("--start", default="", help="a .pt file of an earlier run to go on from"); p.add_argument("--rate", type=float, default=3e-3)
    a = p.parse_args()
    torch.manual_seed(a.seed)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    data = Endless([str(Path(a.beds) / f"{n}.npz") for n in a.use.split(",")], a.hands, a.seed)
    loader = iter(torch.utils.data.DataLoader(data, a.batch, num_workers=a.workers, pin_memory=device == "cuda", prefetch_factor=2))
    net = Net().to(device)
    if a.start:
        net.load_state_dict(torch.load(a.start, map_location=device))
    print("parameters", sum(q.numel() for q in net.parameters()), flush=True)
    average = torch.optim.swa_utils.AveragedModel(net, multi_avg_fn=torch.optim.swa_utils.get_ema_multi_avg_fn(0.998), use_buffers=True)
    best = torch.optim.AdamW(net.parameters(), a.rate, weight_decay=0.02)
    plan = torch.optim.lr_scheduler.OneCycleLR(best, a.rate, total_steps=a.steps, pct_start=0.08)
    weights = torch.tensor([0.7, 1.0, 1.0, 1.3, 1.6, 1.6], device=device)
    start, total = time.time(), 0.0
    for step in range(1, a.steps + 1):
        x, labels, whole = (t.to(device, non_blocking=True) for t in next(loader))
        with torch.autocast(device, dtype=torch.bfloat16):
            out = net(x)
        loss = loss_of(out.float(), labels, whole, weights)
        best.zero_grad(set_to_none=True); loss.backward()
        nn.utils.clip_grad_norm_(net.parameters(), 2.0)
        best.step(); plan.step(); average.update_parameters(net)
        total += loss.item()
        if step % 250 == 0:
            print(f"{step} loss {total / 250:.4f} {time.time() - start:.0f} s", flush=True); total = 0.0
    final = average.module.eval().cpu()
    torch.save(final.state_dict(), Path(a.out).with_suffix(".pt"))
    torch.onnx.export(final, torch.zeros(1, 5, N, N), a.out, input_names=["view"], output_names=["seen"], opset_version=17, dynamo=False)
    print("written", a.out, Path(a.out).stat().st_size, flush=True)


if __name__ == "__main__":
    main()
