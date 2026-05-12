"""Contract tests for the pipeline using the stub detector.

These verify the FastAPI response schema and the post-processing logic
(filter + NMS + packer payload) end-to-end on a non-CUDA machine.
"""

from __future__ import annotations

import dataclasses
import io

import pytest
from PIL import Image

import pipeline
from detectors.stub import StubDetector


@pytest.fixture
def image_path(tmp_path):
    p = tmp_path / "img.jpg"
    Image.new("RGB", (1024, 768), color=(120, 120, 120)).save(p, format="JPEG", quality=90)
    return str(p)


@pytest.fixture(autouse=True)
def _force_stub_detector(monkeypatch):
    """Force the pipeline to use the stub detector regardless of env."""
    monkeypatch.setattr(pipeline, "_DETECTOR_SINGLETON", StubDetector())
    yield


@pytest.mark.unit
def test_process_image_returns_expected_schema(image_path) -> None:
    result = pipeline.process_image(image_path, fallback_focal_pix=1500.0)
    payload = dataclasses.asdict(result)

    # Top-level keys the frontend depends on.
    for key in (
        "image_url",
        "frame_width",
        "frame_height",
        "bb2d",
        "bb3d_all",
        "bb3d_for_packing",
        "pack_items",
        "timings",
        "detector",
    ):
        assert key in payload, f"missing top-level key: {key}"

    # bb2d shape.
    for b in payload["bb2d"]:
        for k in ("x1", "y1", "x2", "y2", "name", "prob", "img_width", "img_height"):
            assert k in b

    # bb3d shape (world frame, gravity-aligned).
    for b in payload["bb3d_all"]:
        for k in (
            "tx", "ty", "tz",
            "qw", "qx", "qy", "qz",
            "sx", "sy", "sz",
            "sem_id", "prob", "name",
        ):
            assert k in b

    # pack_items shape — what the TS packer consumes.
    for item in payload["pack_items"]:
        for k in ("id", "width", "depth", "height", "prob", "label"):
            assert k in item
        assert item["width"] > 0
        assert item["depth"] > 0
        assert item["height"] > 0


@pytest.mark.unit
def test_detector_name_recorded_in_result(image_path) -> None:
    result = pipeline.process_image(image_path, fallback_focal_pix=1500.0)
    assert result.detector == "stub"


@pytest.mark.unit
def test_filter_for_packing_drops_structure_classes() -> None:
    boxes = [
        dict(name="chair",  tx=0, ty=0, tz=0, sx=0.5, sy=0.5, sz=0.9, prob=0.8),
        dict(name="wall",   tx=0, ty=0, tz=0, sx=0.5, sy=0.5, sz=0.9, prob=0.99),
        dict(name="floor",  tx=0, ty=0, tz=0, sx=0.5, sy=0.5, sz=0.9, prob=0.99),
        dict(name="table",  tx=0, ty=0, tz=0, sx=1.2, sy=0.8, sz=0.7, prob=0.7),
    ]
    kept = pipeline.filter_for_packing(boxes, min_prob=0.3)
    assert {b["name"] for b in kept} == {"chair", "table"}


@pytest.mark.unit
def test_filter_for_packing_drops_oversized_and_tiny() -> None:
    boxes = [
        dict(name="ok",     tx=0, ty=0, tz=0, sx=0.5, sy=0.5, sz=0.5, prob=0.8),
        dict(name="huge",   tx=0, ty=0, tz=0, sx=5.0, sy=0.5, sz=0.5, prob=0.8),
        dict(name="speck",  tx=0, ty=0, tz=0, sx=0.01, sy=0.5, sz=0.5, prob=0.8),
    ]
    kept = pipeline.filter_for_packing(boxes, min_prob=0.3)
    assert [b["name"] for b in kept] == ["ok"]


@pytest.mark.unit
def test_nms_3d_removes_overlapping_lower_score() -> None:
    a = dict(name="x", tx=0, ty=0, tz=0, sx=1.0, sy=1.0, sz=1.0, prob=0.9)
    b = dict(name="x", tx=0.1, ty=0.1, tz=0.1, sx=1.0, sy=1.0, sz=1.0, prob=0.5)
    out = pipeline.nms_3d([a, b], iou_thresh=0.4)
    assert len(out) == 1
    assert out[0]["prob"] == 0.9


@pytest.mark.unit
def test_nms_3d_keeps_non_overlapping() -> None:
    a = dict(name="x", tx=0, ty=0, tz=0, sx=1.0, sy=1.0, sz=1.0, prob=0.9)
    b = dict(name="x", tx=5, ty=0, tz=0, sx=1.0, sy=1.0, sz=1.0, prob=0.5)
    out = pipeline.nms_3d([a, b], iou_thresh=0.4)
    assert len(out) == 2
