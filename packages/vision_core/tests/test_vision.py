import numpy as np
import pytest
from vision_core import (
    Box,
    ONNXModel,
    decode,
    detect,
    png,
    segment,
    semantic_mask,
    ssd_boxes,
    suppress,
)


def test_image_pipeline():
    image = np.zeros((32, 40, 3), np.uint8)
    image[4:16, 6:16, 2] = 255
    image[22:28, 20:25, 2] = 255
    image[0, 0, 2] = 255
    np.testing.assert_equal(decode(png(image)), image)
    mask = segment(image, (170, 140, 130), (10, 255, 255))
    assert detect(mask, label="red", min_pixels=2) == [
        Box(6, 4, 10, 12, "red", 1, 120),
        Box(20, 22, 5, 6, "red", 1, 30),
    ]
    assert len(detect(segment(image, (0, 150, 150), (5, 255, 255), opening=1), label="red")) == 2
    assert png(mask).startswith(b"\x89PNG")
    for fail in (
        lambda: decode(b""),
        lambda: decode(b"bad"),
        lambda: detect(image, label="a"),
        lambda: detect(mask, label="a", min_pixels=0),
        lambda: segment(image, (0, 0, 0), (180, 1, 1)),
        lambda: Box(0, 0, 0, 1, "a", 1),
        lambda: suppress([], 2),
    ):
        with pytest.raises(ValueError):
            fail()


def test_decode_outputs():
    rows = np.array(
        [
            [0, 1, 0.9, 0.1, 0, 1.1, 0.5],
            [0, 1, 0.7, 0.1, 0, 1, 0.5],
            [0, 2, 0.8, 0.1, 0, 1, 0.5],
            [0, 5, 0.9, 0, 0, 1, 1],
            [0, 1, 0.9, 0, 0, np.nan, 1],
        ],
        dtype=np.float32,
    )
    boxes = ssd_boxes(rows, (100, 60), ("bg", "a", "b"))
    assert [b.label for b in boxes] == ["a", "b"]
    assert boxes[0].width == 90 and boxes[0].height == 30
    scores = np.array([[[[1, 2]], [[2, 1]]]], dtype=np.float32)
    assert semantic_mask(scores, (4, 2), 1).tolist() == [[255, 255, 0, 0]] * 2
    with pytest.raises(ValueError):
        semantic_mask(scores, (1, 1), 2)
    with pytest.raises(ValueError):
        ssd_boxes(scores, (1, 1), ("bg",))


def test_onnx_preprocessing(tmp_path):
    import onnx
    from onnx import TensorProto, helper

    # Generate a tiny local network to exercise OpenCV's actual ONNX loader and forward pass.
    inputs = helper.make_tensor_value_info("image", TensorProto.FLOAT, [1, 3, 3, 4])
    output = helper.make_tensor_value_info("score", TensorProto.FLOAT, [1, 3, 3, 4])
    graph = helper.make_graph(
        [helper.make_node("Relu", ["image"], ["score"])], "test", [inputs], [output]
    )
    net = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)], ir_version=8)
    onnx.checker.check_model(net)
    onnx.save(net, tmp_path / "local.onnx")
    image = np.zeros((2, 2, 3), np.uint8)
    image[:, :, 2] = 255
    model = ONNXModel(tmp_path / "local.onnx", (4, 3))
    scores = model.infer(image)
    assert scores.shape == (1, 3, 3, 4) and scores[0, 0, 0, 0] == 1
    with pytest.raises(ValueError):
        ONNXModel(tmp_path / "invalid.onnx", (0, 1))
