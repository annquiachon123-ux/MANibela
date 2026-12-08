"""Image helpers: JPEG decoding and low-light enhancement (CLAHE)."""

import cv2
import numpy as np

CLAHE_CLIP_LIMIT = 2.5
CLAHE_GRID_SIZE = (8, 8)


def decode_jpeg(data: bytes):
    """Decode raw image bytes into a BGR frame. Returns None if invalid."""

    if not data:
        return None

    array = np.frombuffer(data, dtype=np.uint8)
    return cv2.imdecode(array, cv2.IMREAD_COLOR)


def mean_brightness(frame) -> float:
    """Average grayscale brightness (0-255)."""

    return float(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).mean())


def enhance_low_light(frame):
    """Boost contrast on the lightness channel only (same as the desktop app)."""

    lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
    l_channel, a_channel, b_channel = cv2.split(lab)

    clahe = cv2.createCLAHE(
        clipLimit=CLAHE_CLIP_LIMIT,
        tileGridSize=CLAHE_GRID_SIZE,
    )

    enhanced_l = clahe.apply(l_channel)

    return cv2.cvtColor(
        cv2.merge((enhanced_l, a_channel, b_channel)),
        cv2.COLOR_LAB2BGR,
    )
