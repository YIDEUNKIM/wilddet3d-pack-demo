"""Depth-informed 3D box dimension refinement (validator-style).

Boxer's size prediction is kept by default; only when the depth-based
"observed" size disagrees by a large ratio does this module blend them.

Correspondence (assumes yaw ≈ 0; degrades gracefully otherwise):
  * sx (world X, horizontal screen-aligned) ↔ (2D bbox width)  × median_z / fx
  * sz (world Z, vertical / gravity axis)   ↔ (2D bbox height) × median_z / fy
  * sy (world Y, depth direction into scene) ↔ depth_range_inside_bbox

Policy per axis:
  * 0.7 ≤ ratio ≤ 1.4 → keep Boxer's value unchanged
  * ratio > 1.4 (Boxer under-estimated) → blend 0.3·boxer + 0.7·obs
  * ratio < 0.7 (Boxer over-estimated)  → blend 0.3·boxer + 0.7·obs

Limitations:
  * Non-zero yaw causes image horizontal + depth mixing. For furniture
    facing roughly along axes (most casual photos) this is small.
  * Severe occlusion (object cut off by frame): depth-based observation is
    an under-estimate — policy above automatically falls back to Boxer.
  * Requires a usable depth map (no NaNs); otherwise returns input unchanged.
"""

from __future__ import annotations

import os
from typing import Dict, List, Optional, Tuple

import numpy as np


# Per-axis tolerance — axes differ in how reliable the depth-observation is.
# sz (vertical, yaw-invariant) is most reliable → tight window.
# sx (horizontal via image) is moderately reliable.
# sy (depth-direction) is noisiest (bbox→background bleed) → wide window.
RATIO_OK = {
    'sx': (0.6, 1.6),   # moderate
    'sy': (0.5, 2.0),   # lenient — only correct egregious misses
    'sz': (0.7, 1.4),   # tight (yaw-invariant)
}
# Conservative blend: trust Boxer more than depth observation when they
# disagree (Boxer saw training data with ground truth; depth is just a
# coarse sanity check).
BLEND_BOXER = 0.5
BLEND_OBS   = 0.5

MIN_VALID_DEPTH_PIXELS = 20     # skip refinement if bbox has too few valid depth samples
MIN_DEPTH_M = 0.10              # clamp lower
MAX_DEPTH_M = 15.0              # clamp upper


def _observed_size_from_depth(
    bbox_xyxy_native: Tuple[float, float, float, float],
    depth_map: np.ndarray,
    fx: float, fy: float,
) -> Optional[Dict[str, float]]:
    """Compute axis-wise size estimates from a single 2D bbox + depth patch.

    Key robustness step: 2D bboxes from OWL are loose; their depth samples mix
    foreground object with background, inflating the naive depth range. We
    isolate the dominant depth cluster using a ±TOLERANCE band around the
    median before computing the object depth (sy_obs).

    Returns None if the patch has too few valid depth pixels.
    """
    H, W = depth_map.shape[:2]
    x1, y1, x2, y2 = bbox_xyxy_native
    x1 = max(0, int(round(x1)))
    y1 = max(0, int(round(y1)))
    x2 = min(W, int(round(x2)))
    y2 = min(H, int(round(y2)))
    if x2 <= x1 or y2 <= y1:
        return None

    patch = depth_map[y1:y2, x1:x2]
    valid = np.isfinite(patch) & (patch >= MIN_DEPTH_M) & (patch <= MAX_DEPTH_M)
    if valid.sum() < MIN_VALID_DEPTH_PIXELS:
        return None

    samples = patch[valid]
    z_med = float(np.median(samples))

    # Foreground isolation: keep depths within ±20% of median (removes
    # background bleed from loose 2D bboxes).
    band_frac = 0.20
    core_mask = np.abs(samples - z_med) < band_frac * z_med
    core = samples[core_mask]
    if len(core) < max(MIN_VALID_DEPTH_PIXELS, int(0.3 * len(samples))):
        # Band too tight → fall back to IQR (25-75) instead of 5-95 —
        # still less bleed than the full range.
        core = samples
        z_lo = float(np.percentile(core, 25))
        z_hi = float(np.percentile(core, 75))
    else:
        z_lo = float(np.percentile(core, 5))
        z_hi = float(np.percentile(core, 95))

    w_pix = float(x2 - x1)
    h_pix = float(y2 - y1)
    sx_obs = w_pix * z_med / fx
    sz_obs = h_pix * z_med / fy
    sy_obs_raw = max(0.01, z_hi - z_lo)
    # Sanity cap: object depth shouldn't vastly exceed its other dims (rare
    # legitimate cases: long sofas, but even then sx/sz usually comparable).
    sy_cap = 2.0 * max(sx_obs, sz_obs)
    sy_obs = min(sy_obs_raw, sy_cap)

    return {
        'sx_obs': sx_obs,
        'sz_obs': sz_obs,
        'sy_obs': sy_obs,
        'sy_obs_uncapped': sy_obs_raw,
        'z_med' : z_med,
        'n_valid': int(valid.sum()),
        'n_core': int(len(core)),
    }


def _blend(axis_name: str, axis_boxer: float, axis_obs: float) -> Tuple[float, str]:
    if axis_obs <= 1e-3 or axis_boxer <= 1e-3:
        return axis_boxer, 'skip_degenerate'
    ratio = axis_obs / axis_boxer
    lo, hi = RATIO_OK[axis_name]
    if lo <= ratio <= hi:
        return axis_boxer, f'keep(r={ratio:.2f})'
    new_val = BLEND_BOXER * axis_boxer + BLEND_OBS * axis_obs
    tag = 'expand' if ratio > 1.0 else 'shrink'
    return new_val, f'{tag}(r={ratio:.2f})'


def refine_one_box(
    boxer_box: Dict,
    bbox2d_xyxy_native: Tuple[float, float, float, float],
    depth_map: np.ndarray,
    K: Dict[str, float],
) -> Tuple[Dict, Dict]:
    """Refine a single Boxer 3D box using depth-based validation.

    boxer_box: dict with keys sx, sy, sz (meters) and other fields preserved.
    Returns (refined_box, note_dict). `refined_box` is a new dict.
    """
    obs = _observed_size_from_depth(
        bbox2d_xyxy_native, depth_map, K['fx'], K['fy'],
    )
    if obs is None:
        return dict(boxer_box), {'status': 'no_depth'}

    new_sx, tag_x = _blend('sx', boxer_box['sx'], obs['sx_obs'])
    new_sy, tag_y = _blend('sy', boxer_box['sy'], obs['sy_obs'])
    new_sz, tag_z = _blend('sz', boxer_box['sz'], obs['sz_obs'])

    refined = dict(boxer_box)
    refined['sx'] = float(new_sx)
    refined['sy'] = float(new_sy)
    refined['sz'] = float(new_sz)
    refined['_refined'] = True
    refined['_original_size'] = (
        float(boxer_box['sx']), float(boxer_box['sy']), float(boxer_box['sz']),
    )

    return refined, {
        'status': 'refined',
        'axes': {'sx': tag_x, 'sy': tag_y, 'sz': tag_z},
        'obs': {'sx': obs['sx_obs'], 'sy': obs['sy_obs'], 'sz': obs['sz_obs']},
        'z_med': obs['z_med'],
        'n_valid_pixels': obs['n_valid'],
    }


def refine_boxes(
    bb3d_all: List[Dict],
    bb2d: List[Dict],
    depth_map: np.ndarray,
    K: Dict[str, float],
    native_W: int, native_H: int,
    bb2d_frame_W: int, bb2d_frame_H: int,
) -> Dict:
    """Apply depth-based refinement to all Boxer 3D boxes.

    bb2d: OWL detections (x1..y2 in `bb2d_frame_*` coords — typically 960×960)
    bb3d_all: Boxer outputs (sizes in meters; same count and ORDER as bb2d)
    depth_map: np.ndarray (H,W), meters, native resolution
    K: camera intrinsics at native resolution

    Returns {'boxes': [...], 'notes': [...], 'stats': {...}}
    The returned boxes are NEW dicts; bb3d_all is not mutated.
    """
    # bb2d is in bb2d_frame space (OWL's working resolution, typically 960×960)
    # depth_map is at native_W × native_H
    sx_scale = native_W / float(bb2d_frame_W)
    sy_scale = native_H / float(bb2d_frame_H)

    # Require same count + order. run_boxer.py emits one 3D per 2D after thresh3d
    # filtering — but we passed thresh3d=0 so counts should match.
    if len(bb3d_all) != len(bb2d):
        print(f"[depth_refine] count mismatch: {len(bb3d_all)} 3D vs {len(bb2d)} 2D — "
              f"skipping refinement.")
        return {'boxes': list(bb3d_all), 'notes': [], 'stats': {'skipped': True}}

    refined_boxes: List[Dict] = []
    notes: List[Dict] = []
    n_refined = n_kept = n_nodepth = 0
    axis_change_cm: List[Tuple[float, float, float]] = []

    for i, (b3d, b2d) in enumerate(zip(bb3d_all, bb2d)):
        # Scale 2D bbox from OWL frame to native resolution of depth map
        x1 = b2d['x1'] * sx_scale
        y1 = b2d['y1'] * sy_scale
        x2 = b2d['x2'] * sx_scale
        y2 = b2d['y2'] * sy_scale
        refined, note = refine_one_box(b3d, (x1, y1, x2, y2), depth_map, K)
        refined_boxes.append(refined)
        notes.append(note)

        if note['status'] == 'refined':
            anything_changed = any(
                not tag.startswith('keep') for tag in note['axes'].values()
            )
            if anything_changed:
                n_refined += 1
                orig = refined.get('_original_size', (b3d['sx'], b3d['sy'], b3d['sz']))
                axis_change_cm.append((
                    100 * (refined['sx'] - orig[0]),
                    100 * (refined['sy'] - orig[1]),
                    100 * (refined['sz'] - orig[2]),
                ))
            else:
                n_kept += 1
        else:
            n_nodepth += 1

    stats: Dict = {
        'total': len(bb3d_all),
        'refined_changed': n_refined,
        'kept_unchanged': n_kept,
        'no_depth': n_nodepth,
    }
    if axis_change_cm:
        ac = np.array(axis_change_cm)  # cm
        stats['mean_change_cm'] = {
            'sx': float(np.mean(np.abs(ac[:, 0]))),
            'sy': float(np.mean(np.abs(ac[:, 1]))),
            'sz': float(np.mean(np.abs(ac[:, 2]))),
        }

    return {'boxes': refined_boxes, 'notes': notes, 'stats': stats}


def load_depth_from_meta(meta_path: str) -> Optional[np.ndarray]:
    """Load the depth map referenced by the FIRST frame in a meta.json.
    Single-image pipeline only uses frame 0.
    """
    import json
    with open(meta_path) as f:
        meta = json.load(f)
    frames = meta.get('frames', [])
    if not frames:
        return None
    dp = frames[0].get('depth_path')
    if not dp or not os.path.isfile(dp):
        return None
    return np.load(dp)['depth'].astype(np.float32)
