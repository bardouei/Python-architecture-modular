"""BGR images, binary masks, connected components and OpenCV DNN inference."""

import math
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import cv2 as cv
import numpy as np
from numpy.typing import NDArray

type Image = NDArray[np.uint8]
type HSV = tuple[int, int, int]
type Scores = NDArray[np.float32]


def _check(image: Image, *, mask: bool = False) -> None:
    if (
        image.dtype != np.uint8
        or not image.size
        or (image.ndim != 2 if mask else image.ndim != 3 or image.shape[-1] != 3)
    ):
        raise ValueError("Expected a uint8 single-channel mask or three-channel BGR image")


def decode(data: bytes) -> Image:
    if not data:
        raise ValueError("Empty image")
    image = cv.imdecode(np.frombuffer(data, dtype=np.uint8), cv.IMREAD_COLOR)
    if image is None:
        raise ValueError("Invalid image")
    return cast(Image, image)


def png(image: Image) -> bytes:
    _check(image, mask=image.ndim == 2)
    ok, output = cv.imencode(".png", image)
    if not ok:
        raise ValueError("Could not encode PNG")
    return output.tobytes()


def segment(image: Image, lower: HSV, upper: HSV, *, opening: int = 0) -> Image:
    """Threshold HSV, including hue intervals that wrap around the red boundary."""
    _check(image)
    if (
        not 0 <= opening <= 31
        or not 0 <= lower[0] <= 179
        or not 0 <= upper[0] <= 179
        or not 0 <= lower[1] <= upper[1] <= 255
        or not 0 <= lower[2] <= upper[2] <= 255
    ):
        raise ValueError("Invalid HSV range or opening radius")
    hsv = cv.cvtColor(image, cv.COLOR_BGR2HSV)
    if lower[0] <= upper[0]:
        result = cv.inRange(hsv, lower, upper)
    else:
        first = cv.inRange(hsv, lower, (179, upper[1], upper[2]))
        second = cv.inRange(hsv, (0, lower[1], lower[2]), upper)
        result = cv.bitwise_or(first, second)
    if opening:
        side = 2 * opening + 1
        kernel = cv.getStructuringElement(cv.MORPH_ELLIPSE, (side, side))
        result = cv.morphologyEx(result, cv.MORPH_OPEN, kernel)
    return cast(Image, result)


@dataclass(frozen=True)
class Box:
    x: int
    y: int
    width: int
    height: int
    label: str
    score: float
    pixels: int | None = None

    def __post_init__(self) -> None:
        if (
            min(self.x, self.y) < 0
            or min(self.width, self.height) < 1
            or not self.label.strip()
            or not 0 <= self.score <= 1
        ):
            raise ValueError("Invalid detection")


def detect(mask: Image, *, label: str, min_pixels: int = 1) -> list[Box]:
    """Report each connected foreground region. Score is the bounding box fill ratio."""
    _check(mask, mask=True)
    if min_pixels < 1:
        raise ValueError("Minimum area must be positive")
    _, _, stats, _ = cv.connectedComponentsWithStats(mask, connectivity=8)
    boxes = []
    for row in stats[1:]:
        x, y, w, h, area = map(int, row)
        if area >= min_pixels:
            boxes.append(Box(x, y, w, h, label, area / (w * h), area))
    return sorted(boxes, key=lambda box: (box.y, box.x))


def suppress(boxes: list[Box], iou: float = 0.5) -> list[Box]:
    if not 0 <= iou <= 1:
        raise ValueError("Invalid overlap threshold")
    keep: list[Box] = []
    for b in sorted(boxes, key=lambda b: -b.score):
        for other in keep:
            if other.label != b.label:
                continue
            w = max(0, min(b.x + b.width, other.x + other.width) - max(b.x, other.x))
            h = max(0, min(b.y + b.height, other.y + other.height) - max(b.y, other.y))
            if w * h / (b.width * b.height + other.width * other.height - w * h) > iou:
                break
        else:
            keep.append(b)
    return keep


def ssd_boxes(
    output: Scores, size: tuple[int, int], labels: tuple[str, ...], *, threshold: float = 0.5
) -> list[Box]:
    """Decode rows of batch index, class, score and normalized corner coordinates."""
    w, h = size
    if (
        not 0 <= threshold <= 1
        or not labels
        or min(size) < 1
        or output.ndim < 2
        or output.shape[-1] != 7
    ):
        raise ValueError("Invalid SSD output or configuration")
    boxes = []
    for batch, index, confidence, x1, y1, x2, y2 in output.reshape(-1, 7).tolist():
        if (
            batch != 0
            or not threshold <= confidence <= 1
            or not index.is_integer()
            or not 0 <= index < len(labels)
        ):
            continue
        if not all(math.isfinite(v) for v in (x1, y1, x2, y2)):
            continue
        left, top = max(0, round(x1 * w)), max(0, round(y1 * h))
        right, bottom = min(w, round(x2 * w)), min(h, round(y2 * h))
        if right > left and bottom > top:
            boxes.append(Box(left, top, right - left, bottom - top, labels[int(index)], confidence))
    return suppress(boxes)


def semantic_mask(output: Scores, size: tuple[int, int], class_id: int) -> Image:
    """Resize a selected class mask from one NCHW multiclass score tensor."""
    if (
        output.ndim != 4
        or output.shape[0] != 1
        or output.shape[1] < 2
        or not output.size
        or not 0 <= class_id < output.shape[1]
        or min(size) < 1
        or not np.isfinite(output).all()
    ):
        raise ValueError("Invalid segmentation scores")
    mask = (output[0].argmax(axis=0) == class_id).astype(np.uint8) * 255
    return cast(Image, cv.resize(mask, size, interpolation=cv.INTER_NEAREST))


class ONNXModel:
    """Single-output OpenCV DNN model. Use one instance per inference worker."""

    def __init__(
        self,
        path: Path,
        size: tuple[int, int],
        *,
        scale: float = 1 / 255,
        mean: tuple[float, float, float] = (0, 0, 0),
        rgb: bool = True,
    ):
        if min(size) < 1 or not math.isfinite(scale):
            raise ValueError("Invalid network input configuration")
        self._net = cv.dnn.readNetFromONNX(str(path))
        self._size = size
        self._scale = scale
        self._mean = mean
        self._rgb = rgb

    def infer(self, image: Image) -> Scores:
        _check(image)
        blob = cv.dnn.blobFromImage(
            image,
            scalefactor=self._scale,
            size=self._size,
            mean=self._mean,
            swapRB=self._rgb,
            crop=False,
        )
        self._net.setInput(blob)
        return np.asarray(self._net.forward(), dtype=np.float32)
