# VisionCore

Decode and encode images, segment color ranges, extract boxes and run local OpenCV DNN models.

```python
import numpy as np
from vision_core import detect, segment, decode, png

frame = np.zeros((24, 32, 3), dtype=np.uint8)
frame[3:12, 4:18, 1] = 255
mask = segment(decode(png(frame)), (40, 100, 100), (85, 255, 255))
(box,) = detect(mask, label="marker", min_pixels=5)
assert (box.x, box.y, box.width, box.height) == (4, 3, 14, 9)
```

Inputs use BGR bytes. Hue can wrap at 179. Component scores are fill ratios. Configure `ONNXModel` with the width, height, scale, mean and RGB order required by your own single-output model. `infer` resizes the frame. Use `ssd_boxes` for normalized SSD rows or `semantic_mask` for NCHW multiclass scores. Apply model-specific preprocessing as needed. Limit untrusted uploads before decoding. No weights are downloaded.
