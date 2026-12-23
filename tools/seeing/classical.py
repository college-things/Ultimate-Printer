"""The same question answered without a network, to see whether the network earns its place: colour for hands,
`bed.find_paper` for the page. `evaluate.py --classical` measures it. It is not used by the machine."""
from __future__ import annotations

import cv2
import numpy as np

from writemachine import bed, seeing


def look(photo, camera, before=None):
    fine, shown = seeing._view(photo, camera)
    view = cv2.resize(fine, (seeing.SIZE, seeing.SIZE), interpolation=cv2.INTER_AREA)
    y, x = np.mgrid[:seeing.SIZE, :seeing.SIZE] + 0.5
    x, y = x + seeing.X0, y + seeing.Y0
    over = (x > 16) & (x < 232) & (y > 22) & (y < 221)
    answer = seeing.Seen(sees="unsure", sure=0.5, kind=None, corners=None, written=0.0, turned=0.0, same_as_before=False)
    answer.detail = seeing.Detail(camera)
    if np.percentile(view.max(axis=2)[over], 90) < seeing.DARK:
        answer.update(sees="dark", sure=0.9)
        return answer
    # Paper and plate are nearly grey in the light of the room. What is much redder than the middle of the bed is skin.
    colour = cv2.GaussianBlur(view.astype(np.float32), (0, 0), 1.5) + 2
    colour = colour / np.median(colour[over], axis=0)
    red = (colour[..., 2] > 1.18 * colour[..., 1]) & (colour[..., 2] > 1.3 * colour[..., 0])
    foreign = red | (colour.max(axis=2) > 1.6 * colour.min(axis=2))
    red = cv2.morphologyEx((foreign & over).astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5)))
    if seeing._biggest(red)[1] > 150:
        answer.update(sees="hand", sure=0.7)
        return answer
    page = bed.find_paper(photo, camera)
    if page is not None:
        answer.detail.outline = page
        answer.update(sees="page", sure=0.8, corners=page.tolist(), turned=seeing._turned(page), kind="squared")
        return answer
    # The bare plate is mottled all over; a sheet that was not made out is smooth.
    gray = cv2.cvtColor(view, cv2.COLOR_BGR2GRAY).astype(np.float32)
    rough = cv2.GaussianBlur(np.abs(gray - cv2.GaussianBlur(gray, (0, 0), 3)), (0, 0), 6) / np.maximum(cv2.GaussianBlur(gray, (0, 0), 6), 3)
    if (rough[over] > 0.012).mean() > 0.9:
        answer.update(sees="empty", sure=0.6)
    return answer
