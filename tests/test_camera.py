"""Unit tests for EXIF → intrinsics extraction."""

from __future__ import annotations

import io

import numpy as np
import pytest
from PIL import Image

import camera


def _make_jpeg(width: int, height: int) -> bytes:
    img = Image.new("RGB", (width, height), color=(128, 128, 128))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


@pytest.mark.unit
def test_focal_pixels_from_35mm_equiv_matches_diagonal_identity() -> None:
    # FocalLengthIn35mmFilm == 26mm, image 4032x3024 (iPhone-ish).
    f_pix = camera._focal_pixels_from_35mm_equiv(26.0, 4032, 3024)
    assert 3000 < f_pix < 3200  # ~ 3030 px


@pytest.mark.unit
def test_extract_intrinsics_with_override(tmp_path) -> None:
    p = tmp_path / "img.jpg"
    p.write_bytes(_make_jpeg(800, 600))
    intr = camera.extract_intrinsics(str(p), focal_pix_override=1000.0)
    assert intr.width == 800
    assert intr.height == 600
    assert intr.fx == 1000.0
    assert intr.cx == 400.0
    assert intr.cy == 300.0
    assert intr.source == "override"
    K = intr.as_matrix()
    assert K.shape == (3, 3)
    assert K[0, 0] == 1000.0
    assert K[2, 2] == 1.0


@pytest.mark.unit
def test_extract_intrinsics_fallback_when_no_exif(tmp_path) -> None:
    p = tmp_path / "img.jpg"
    p.write_bytes(_make_jpeg(640, 480))
    intr = camera.extract_intrinsics(str(p), fallback_focal_pix=500.0)
    assert intr.fx == 500.0
    assert intr.source == "fallback"


@pytest.mark.unit
def test_extract_intrinsics_raises_when_no_focal_available(tmp_path) -> None:
    p = tmp_path / "img.jpg"
    p.write_bytes(_make_jpeg(640, 480))
    with pytest.raises(RuntimeError, match="No FocalLengthIn35mmFilm"):
        camera.extract_intrinsics(str(p))


@pytest.mark.unit
def test_matrix_principal_point_is_image_center(tmp_path) -> None:
    p = tmp_path / "img.jpg"
    p.write_bytes(_make_jpeg(1920, 1080))
    intr = camera.extract_intrinsics(str(p), focal_pix_override=1500.0)
    K = intr.as_matrix()
    assert K[0, 2] == pytest.approx(960.0)
    assert K[1, 2] == pytest.approx(540.0)


@pytest.mark.unit
def test_matrix_is_float64() -> None:
    intr = camera.CameraIntrinsics(
        width=1, height=1, fx=1.0, fy=1.0, cx=0.5, cy=0.5, source="test"
    )
    assert intr.as_matrix().dtype == np.float64
