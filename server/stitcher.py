"""Production 48-bit rigid flatbed scan stitcher with focus-guided seam & Laplacian pyramid multiband blending.

Designed specifically for flatbed scanners (Canon LiDE 400):
- Rigid/similarity alignment (rotation + translation, scale ~ 1.0) — zero perspective distortion.
- Automatic 0°/90°/180°/270° handling via SIFT + RANSAC + full-resolution 1:1 overlap refinement.
- Focus-guided seam selection: prefers the sharper scan in the overlap (eliminating CIS defocus
  where thick paper lifts slightly off the glass at overhanging edges).
- 6-level Laplacian pyramid multiband blending + Lanczos4 resampling in native 16-bit/48-bit RGB.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import cv2
import numpy as np


def _to_8bit_gray(img: np.ndarray) -> np.ndarray:
    if img.dtype == np.uint16:
        img8 = (img >> 8).astype(np.uint8)
    else:
        img8 = img.astype(np.uint8)
    if img8.ndim == 3:
        return cv2.cvtColor(img8, cv2.COLOR_BGR2GRAY)
    return img8


def _ensure_bgr(img: np.ndarray) -> np.ndarray:
    if img.ndim == 2:
        return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    if img.ndim == 3 and img.shape[2] == 4:
        return img[:, :, :3]
    return img


def fit_rigid_transform(img_a: np.ndarray, img_b: np.ndarray) -> tuple[np.ndarray, dict[str, Any]]:
    """Find rigid alignment (rotation + translation, scale~1) mapping img_b -> img_a coordinates."""
    ha, wa = img_a.shape[:2]
    hb, wb = img_b.shape[:2]
    # Pick working scale so longest side is ~1800px (fast & feature-rich even for huge canvases)
    scale = min(0.35, 1800.0 / float(max(ha, wa, hb, wb)))

    ga = cv2.resize(_to_8bit_gray(img_a), None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    gb = cv2.resize(_to_8bit_gray(img_b), None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)

    sift = cv2.SIFT_create(nfeatures=12000)
    kp_a, des_a = sift.detectAndCompute(ga, None)
    kp_b, des_b = sift.detectAndCompute(gb, None)

    if des_a is None or des_b is None or len(kp_a) < 10 or len(kp_b) < 10:
        raise RuntimeError("Zu wenige gemeinsame Bildmerkmale gefunden.")

    bf = cv2.BFMatcher(cv2.NORM_L2)
    matches = bf.knnMatch(des_b, des_a, k=2)
    good = [m for m, n in matches if m.distance < 0.72 * n.distance]
    if len(good) < 10:
        # Relax ratio slightly for minimalist / low-texture artworks
        good = [m for m, n in matches if m.distance < 0.78 * n.distance]
    if len(good) < 8:
        raise RuntimeError(f"Zu wenige gemeinsame Merkmals-Matches ({len(good)}) — haben die Scans genug Überlappung?")

    pts_b = np.float32([kp_b[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    pts_a = np.float32([kp_a[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)

    M_low, inliers = cv2.estimateAffinePartial2D(
        pts_b, pts_a, method=cv2.RANSAC, ransacReprojThreshold=3.0, maxIters=5000, confidence=0.999
    )
    if M_low is None or inliers is None:
        raise RuntimeError("Rigide Ausrichtung fehlgeschlagen.")

    inlier_count = int(inliers.sum())
    if inlier_count < 8:
        raise RuntimeError(f"Zu wenige konsistente Übereinstimmungen ({inlier_count}).")

    a, _, tx_low = float(M_low[0, 0]), float(M_low[0, 1]), float(M_low[0, 2])
    c, _, ty_low = float(M_low[1, 0]), float(M_low[1, 1]), float(M_low[1, 2])
    fitted_scale = math.hypot(a, c)
    if not (0.97 <= fitted_scale <= 1.03):
        raise RuntimeError(
            f"Unplausibler Maßstab ({fitted_scale:.3f}) — Scans passen vermutlich nicht zusammen oder haben unterschiedliche DPI."
        )

    angle_rad = math.atan2(c, a)
    angle_deg = math.degrees(angle_rad)

    use_scale = fitted_scale if abs(fitted_scale - 1.0) <= 0.004 else 1.0
    cos_t = use_scale * math.cos(angle_rad)
    sin_t = use_scale * math.sin(angle_rad)
    M_full = np.array(
        [
            [cos_t, -sin_t, tx_low / scale],
            [sin_t, cos_t, ty_low / scale],
        ],
        dtype=np.float64,
    )

    # Full-resolution 1:1 SIFT refinement strictly inside the overlap ROI
    corners_b = np.array([[0, 0, 1], [wb, 0, 1], [wb, hb, 1], [0, hb, 1]], dtype=np.float64)
    warped_corners = (M_full @ corners_b.T).T
    ox0 = max(0, int(math.floor(warped_corners[:, 0].min())) - 50)
    oy0 = max(0, int(math.floor(warped_corners[:, 1].min())) - 50)
    ox1 = min(wa, int(math.ceil(warped_corners[:, 0].max())) + 50)
    oy1 = min(ha, int(math.ceil(warped_corners[:, 1].max())) + 50)

    reproj_err_px: float | None = None
    if ox1 - ox0 > 200 and oy1 - oy0 > 200:
        # Cap refinement ROI resolution if overlap is huge to keep memory & time crisp
        roi_w, roi_h = ox1 - ox0, oy1 - oy0
        ref_scale = min(1.0, 4000.0 / float(max(roi_w, roi_h)))

        M_roi = M_full.copy()
        M_roi[0, 2] -= ox0
        M_roi[1, 2] -= oy0
        roi_a = _to_8bit_gray(img_a[oy0:oy1, ox0:ox1])
        roi_b = cv2.warpAffine(_to_8bit_gray(img_b), M_roi, (roi_w, roi_h), flags=cv2.INTER_LINEAR, borderValue=0)
        mask_b = cv2.warpAffine(
            np.full((hb, wb), 255, dtype=np.uint8), M_roi, (roi_w, roi_h), flags=cv2.INTER_NEAREST
        )
        mask_b = cv2.erode(mask_b, np.ones((65, 65), np.uint8))

        if ref_scale < 1.0:
            roi_a_r = cv2.resize(roi_a, None, fx=ref_scale, fy=ref_scale, interpolation=cv2.INTER_AREA)
            roi_b_r = cv2.resize(roi_b, None, fx=ref_scale, fy=ref_scale, interpolation=cv2.INTER_AREA)
            mask_r = cv2.resize(mask_b, (roi_a_r.shape[1], roi_a_r.shape[0]), interpolation=cv2.INTER_NEAREST)
        else:
            roi_a_r, roi_b_r, mask_r = roi_a, roi_b, mask_b

        sift_hi = cv2.SIFT_create(nfeatures=6000)
        k1, d1 = sift_hi.detectAndCompute(roi_a_r, mask_r)
        k2, d2 = sift_hi.detectAndCompute(roi_b_r, mask_r)
        if d1 is not None and d2 is not None and len(k1) >= 16 and len(k2) >= 16:
            m_hi = bf.knnMatch(d2, d1, k=2)
            g_hi = [m for m, n in m_hi if m.distance < 0.70 * n.distance]
            if len(g_hi) >= 12:
                p2 = np.float32([k2[m.queryIdx].pt for m in g_hi]).reshape(-1, 1, 2) / ref_scale
                p1 = np.float32([k1[m.trainIdx].pt for m in g_hi]).reshape(-1, 1, 2) / ref_scale
                dM, inl_hi = cv2.estimateAffinePartial2D(
                    p2, p1, method=cv2.RANSAC, ransacReprojThreshold=2.0, maxIters=5000, confidence=0.999
                )
                if dM is not None and inl_hi is not None and int(inl_hi.sum()) >= 12:
                    T_to_roi = np.array([[1, 0, -ox0], [0, 1, -oy0], [0, 0, 1]], dtype=np.float64)
                    T_from_roi = np.array([[1, 0, ox0], [0, 1, oy0], [0, 0, 1]], dtype=np.float64)
                    dM3 = np.vstack([dM, [0, 0, 1]])
                    M3 = np.vstack([M_full, [0, 0, 1]])
                    M_refined = (T_from_roi @ dM3 @ T_to_roi @ M3)[:2, :]

                    mask_in = inl_hi.ravel().astype(bool)
                    p2_in = p2[mask_in].reshape(-1, 2)
                    p1_in = p1[mask_in].reshape(-1, 2)
                    pred = (dM[:, :2] @ p2_in.T).T + dM[:, 2]
                    errs = np.linalg.norm(pred - p1_in, axis=1)
                    reproj_err_px = round(float(np.median(errs)), 3)
                    M_full = M_refined
                    inlier_count = int(inl_hi.sum())
                    angle_deg = math.degrees(math.atan2(M_full[1, 0], M_full[0, 0]))
                    fitted_scale = math.hypot(M_full[0, 0], M_full[1, 0])

    return M_full, {
        "angle_deg": round(angle_deg, 3),
        "scale": round(fitted_scale, 5),
        "inliers": inlier_count,
        "median_error_px": reproj_err_px,
    }


def _multiband_blend_band(
    img_a: np.ndarray,
    img_b: np.ndarray,
    hard_mask_a: np.ndarray,
    levels: int = 6,
) -> np.ndarray:
    """Laplacian-pyramid multiband blend in float32 (wide low-freq smooth, crisp high-freq texture)."""
    h, w = img_a.shape[:2]
    # Reduce levels if ROI is very small
    while levels > 2 and min(h, w) < (1 << levels):
        levels -= 1
    mult = 1 << levels
    pad_h = (mult - (h % mult)) % mult
    pad_w = (mult - (w % mult)) % mult

    a = cv2.copyMakeBorder(img_a.astype(np.float32), 0, pad_h, 0, pad_w, cv2.BORDER_REFLECT_101)
    b = cv2.copyMakeBorder(img_b.astype(np.float32), 0, pad_h, 0, pad_w, cv2.BORDER_REFLECT_101)
    m = cv2.copyMakeBorder(hard_mask_a.astype(np.float32), 0, pad_h, 0, pad_w, cv2.BORDER_REPLICATE)

    gp_a, gp_b, gp_m = [a], [b], [m]
    for _ in range(levels):
        gp_a.append(cv2.pyrDown(gp_a[-1]))
        gp_b.append(cv2.pyrDown(gp_b[-1]))
        gp_m.append(cv2.pyrDown(gp_m[-1]))

    blended_pyr = []
    m_top = gp_m[levels][:, :, None]
    blended_pyr.append(gp_a[levels] * m_top + gp_b[levels] * (1.0 - m_top))

    for lvl in range(levels - 1, -1, -1):
        up_a = cv2.pyrUp(gp_a[lvl + 1], dstsize=(gp_a[lvl].shape[1], gp_a[lvl].shape[0]))
        up_b = cv2.pyrUp(gp_b[lvl + 1], dstsize=(gp_b[lvl].shape[1], gp_b[lvl].shape[0]))
        m_lvl = gp_m[lvl][:, :, None]
        blended_pyr.append((gp_a[lvl] - up_a) * m_lvl + (gp_b[lvl] - up_b) * (1.0 - m_lvl))

    out = blended_pyr[0]
    for lap in blended_pyr[1:]:
        out = cv2.pyrUp(out, dstsize=(lap.shape[1], lap.shape[0])) + lap

    return out[:h, :w]


def stitch_two_arrays(
    img_a: np.ndarray,
    img_b: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict[str, Any]]:
    """Stitch two 48-bit or 24-bit BGR images using focus-guided seam + Laplacian multiband blending.
    Returns (stitched_img, overlap_mask, seam_diff_map, stats).
    """
    img_a = _ensure_bgr(img_a)
    img_b = _ensure_bgr(img_b)
    if img_a.dtype != img_b.dtype:
        # Promote 8-bit to 16-bit if mixed
        if img_a.dtype == np.uint8:
            img_a = img_a.astype(np.uint16) * 257
        if img_b.dtype == np.uint8:
            img_b = img_b.astype(np.uint16) * 257

    M_full, stats = fit_rigid_transform(img_a, img_b)

    ha, wa = img_a.shape[:2]
    hb, wb = img_b.shape[:2]
    corners_a = np.array([[0, 0], [wa, 0], [wa, ha], [0, ha]], dtype=np.float64)
    corners_b_h = np.array([[0, 0, 1], [wb, 0, 1], [wb, hb, 1], [0, hb, 1]], dtype=np.float64)
    corners_b = (M_full @ corners_b_h.T).T

    all_pts = np.vstack([corners_a, corners_b])
    min_x = int(math.floor(all_pts[:, 0].min()))
    min_y = int(math.floor(all_pts[:, 1].min()))
    max_x = int(math.ceil(all_pts[:, 0].max()))
    max_y = int(math.ceil(all_pts[:, 1].max()))

    out_w = max_x - min_x
    out_h = max_y - min_y
    if out_w * out_h > 350_000_000:
        raise RuntimeError(f"Ergebnisbild zu groß ({out_w}×{out_h} px) — Ausrichtung möglicherweise fehlgeschlagen.")

    M_a = np.array([[1.0, 0.0, -min_x], [0.0, 1.0, -min_y]], dtype=np.float64)
    M_b = M_full.copy()
    M_b[0, 2] -= min_x
    M_b[1, 2] -= min_y

    # Trim 36px (~1.5mm at 600 DPI) off raw glass borders inside overlap only
    edge_trim = min(36, min(ha, wa, hb, wb) // 12)
    valid_a_src = np.zeros((ha, wa), dtype=np.uint8)
    valid_a_src[edge_trim : ha - edge_trim, edge_trim : wa - edge_trim] = 255
    valid_b_src = np.zeros((hb, wb), dtype=np.uint8)
    valid_b_src[edge_trim : hb - edge_trim, edge_trim : wb - edge_trim] = 255

    mask_a_full = cv2.warpAffine(np.full((ha, wa), 255, dtype=np.uint8), M_a, (out_w, out_h), flags=cv2.INTER_NEAREST)
    mask_b_full = cv2.warpAffine(np.full((hb, wb), 255, dtype=np.uint8), M_b, (out_w, out_h), flags=cv2.INTER_NEAREST)
    mask_a = cv2.warpAffine(valid_a_src, M_a, (out_w, out_h), flags=cv2.INTER_NEAREST)
    mask_b = cv2.warpAffine(valid_b_src, M_b, (out_w, out_h), flags=cv2.INTER_NEAREST)

    warped_a = cv2.warpAffine(img_a, M_a, (out_w, out_h), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REPLICATE)
    warped_b = cv2.warpAffine(img_b, M_b, (out_w, out_h), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REPLICATE)

    overlap = (mask_a > 0) & (mask_b > 0)
    max_val = 65535.0 if img_a.dtype == np.uint16 else 255.0

    # Neutral paper white-balance match (only on bright neutral pixels in overlap)
    gain_b = [1.0, 1.0, 1.0]
    if overlap.sum() > 10000:
        ys, xs = np.where(overlap)
        step = max(1, len(ys) // 60000)
        sa = warped_a[ys[::step], xs[::step]].astype(np.float64)
        sb = warped_b[ys[::step], xs[::step]].astype(np.float64)
        bright = (sa.min(axis=1) > 0.72 * max_val) & (sb.min(axis=1) > 0.72 * max_val)
        if bright.sum() > 500:
            pa, pb = sa[bright], sb[bright]
            for ch in range(3):
                med_a, med_b = np.median(pa[:, ch]), np.median(pb[:, ch])
                if med_b > 100:
                    gain_b[ch] = float(np.clip(med_a / med_b, 0.98, 1.02))

    if any(abs(g - 1.0) > 0.001 for g in gain_b):
        wb_f = warped_b.astype(np.float32)
        for ch in range(3):
            wb_f[:, :, ch] *= gain_b[ch]
        warped_b = np.clip(wb_f, 0.0, max_val).astype(img_a.dtype)

    # Focus-guided seam selection: prefer sharper paper/stroke region in overlap
    gray_a_ov = _to_8bit_gray(warped_a)
    gray_b_ov = _to_8bit_gray(warped_b)

    only_a = (mask_a_full > 0) & (mask_b_full == 0)
    only_b = (mask_b_full > 0) & (mask_a_full == 0)
    dist_to_only_a = cv2.distanceTransform((~only_a).astype(np.uint8), cv2.DIST_L2, 5)
    dist_to_only_b = cv2.distanceTransform((~only_b).astype(np.uint8), cv2.DIST_L2, 5)
    center_prior = (dist_to_only_b - dist_to_only_a) / (dist_to_only_a + dist_to_only_b + 1e-6)

    s_sh = 0.25
    ga_s = cv2.resize(gray_a_ov, None, fx=s_sh, fy=s_sh, interpolation=cv2.INTER_AREA).astype(np.float32)
    gb_s = cv2.resize(gray_b_ov, None, fx=s_sh, fy=s_sh, interpolation=cv2.INTER_AREA).astype(np.float32)
    lap_a = np.abs(cv2.Laplacian(ga_s, cv2.CV_32F, ksize=3))
    lap_b = np.abs(cv2.Laplacian(gb_s, cv2.CV_32F, ksize=3))
    sharp_a = cv2.GaussianBlur(lap_a, (0, 0), sigmaX=28, sigmaY=28)
    sharp_b = cv2.GaussianBlur(lap_b, (0, 0), sigmaX=28, sigmaY=28)
    sharp_diff_s = (sharp_a - sharp_b) / (sharp_a + sharp_b + 1e-3)
    sharp_diff = cv2.resize(sharp_diff_s, (out_w, out_h), interpolation=cv2.INTER_LINEAR)

    dist_a = cv2.distanceTransform(mask_a, cv2.DIST_L2, 5)
    dist_b = cv2.distanceTransform(mask_b, cv2.DIST_L2, 5)
    edge_guard = np.clip((dist_a - dist_b) / 120.0, -1.0, 1.0)

    score = 1.6 * sharp_diff + 0.55 * center_prior + 0.25 * edge_guard
    score_s = cv2.resize(score, None, fx=0.125, fy=0.125, interpolation=cv2.INTER_AREA)
    score_s = cv2.GaussianBlur(score_s, (0, 0), sigmaX=12, sigmaY=12)
    score_smooth = cv2.resize(score_s, (out_w, out_h), interpolation=cv2.INTER_LINEAR)

    hard_mask_a = (score_smooth >= 0.0).astype(np.float32)
    hard_mask_a[only_a] = 1.0
    hard_mask_a[only_b] = 0.0
    hard_mask_a[(mask_a == 0) & (mask_b > 0)] = 0.0
    hard_mask_a[(mask_b == 0) & (mask_a > 0)] = 1.0

    diff = cv2.distanceTransform((hard_mask_a > 0.5).astype(np.uint8), cv2.DIST_L2, 5) - cv2.distanceTransform(
        (hard_mask_a <= 0.5).astype(np.uint8), cv2.DIST_L2, 5
    )

    out_img = np.where(hard_mask_a[:, :, None] > 0.5, warped_a, warped_b)

    # 6-level Laplacian pyramid multiband blend on tight ROI around the chosen seam
    seam_band = overlap & (np.abs(diff) < 3.0)
    sy_all, sx_all = np.where(seam_band)
    if len(sy_all) > 0:
        margin = 320
        bx0 = max(0, int(sx_all.min()) - margin)
        bx1 = min(out_w, int(sx_all.max()) + margin)
        by0 = max(0, int(sy_all.min()) - margin)
        by1 = min(out_h, int(sy_all.max()) + margin)

        roi_a = warped_a[by0:by1, bx0:bx1].copy()
        roi_b = warped_b[by0:by1, bx0:bx1].copy()
        roi_ma = mask_a_full[by0:by1, bx0:bx1] > 0
        roi_mb = mask_b_full[by0:by1, bx0:bx1] > 0
        roi_a[~roi_ma] = roi_b[~roi_ma]
        roi_b[~roi_mb] = roi_a[~roi_mb]

        blended_roi = _multiband_blend_band(roi_a, roi_b, hard_mask_a[by0:by1, bx0:bx1], levels=6)
        blended_roi_u = np.clip(blended_roi, 0.0, max_val).astype(img_a.dtype)

        inner_pad = 64
        ix0 = bx0 + (inner_pad if bx0 > 0 else 0)
        ix1 = bx1 - (inner_pad if bx1 < out_w else 0)
        iy0 = by0 + (inner_pad if by0 > 0 else 0)
        iy1 = by1 - (inner_pad if by1 < out_h else 0)
        out_img[iy0:iy1, ix0:ix1] = blended_roi_u[iy0 - by0 : iy1 - by0, ix0 - bx0 : ix1 - bx0]

    # Clean rectangular crop (rows & cols with >=99.5% real scan coverage; preserves orientation)
    valid_union = (mask_a_full > 0) | (mask_b_full > 0)
    if out_w >= out_h:
        row_full = valid_union.mean(axis=1) > 0.995
        if row_full.any():
            ry = np.where(row_full)[0]
            y_top, y_bot = int(ry[0]), int(ry[-1]) + 1
            col_full = valid_union[y_top:y_bot].mean(axis=0) > 0.995
            cx = np.where(col_full)[0] if col_full.any() else np.array([0, out_w - 1])
            x_left, x_right = int(cx[0]), int(cx[-1]) + 1
            out_img = out_img[y_top:y_bot, x_left:x_right]
            overlap = overlap[y_top:y_bot, x_left:x_right]
            diff = diff[y_top:y_bot, x_left:x_right]
    else:
        col_full = valid_union.mean(axis=0) > 0.995
        if col_full.any():
            cx = np.where(col_full)[0]
            x_left, x_right = int(cx[0]), int(cx[-1]) + 1
            row_full = valid_union[:, x_left:x_right].mean(axis=1) > 0.995
            ry = np.where(row_full)[0] if row_full.any() else np.array([0, out_h - 1])
            y_top, y_bot = int(ry[0]), int(ry[-1]) + 1
            out_img = out_img[y_top:y_bot, x_left:x_right]
            overlap = overlap[y_top:y_bot, x_left:x_right]
            diff = diff[y_top:y_bot, x_left:x_right]

    out_h, out_w = out_img.shape[:2]
    return out_img, overlap, diff, {
        **stats,
        "gain_b": [round(g, 4) for g in gain_b],
        "output_width": out_w,
        "output_height": out_h,
        "overlap_pixels": int(overlap.sum()),
    }


def _render_seam_strip(
    out_8: np.ndarray,
    overlap: np.ndarray,
    diff: np.ndarray,
    out_seam_path: Path,
) -> bool:
    """Create a 3-panel 1:1 full-resolution seam inspection strip (handles both vertical & horizontal seams)."""
    out_h, out_w = out_8.shape[:2]
    seam_mask = overlap & (np.abs(diff) < 3.0)
    sy, sx = np.where(seam_mask)
    if len(sy) == 0:
        return False

    span_y = int(sy.max() - sy.min())
    span_x = int(sx.max() - sx.min())
    is_vertical = span_y >= span_x
    order = np.argsort(sy) if is_vertical else np.argsort(sx)
    sy, sx = sy[order], sx[order]

    crop_sz = min(640, out_h, out_w)
    half = crop_sz // 2
    labels = (
        ("Rand Oben 1:1", "Mitte 1:1", "Rand Unten 1:1")
        if is_vertical
        else ("Rand Links 1:1", "Mitte 1:1", "Rand Rechts 1:1")
    )
    fracs = (0.05, 0.50, 0.95)
    crops = []
    for frac, label in zip(fracs, labels):
        idx = min(len(sy) - 1, max(0, int(len(sy) * frac)))
        cy, cx = int(sy[idx]), int(sx[idx])
        y0 = max(0, min(out_h - crop_sz, cy - half))
        x0 = max(0, min(out_w - crop_sz, cx - half))
        crop = out_8[y0 : y0 + crop_sz, x0 : x0 + crop_sz].copy()

        # Subtle red seam tick marks ONLY on the outer 20px border
        if is_vertical:
            tx = cx - x0
            cv2.line(crop, (tx, 0), (tx, 20), (40, 40, 220), 2)
            cv2.line(crop, (tx, crop_sz - 20), (tx, crop_sz), (40, 40, 220), 2)
        else:
            ty = cy - y0
            cv2.line(crop, (0, ty), (20, ty), (40, 40, 220), 2)
            cv2.line(crop, (crop_sz - 20, ty), (crop_sz, ty), (40, 40, 220), 2)

        cv2.rectangle(crop, (0, 0), (crop_sz - 1, crop_sz - 1), (220, 220, 220), 2)
        cv2.rectangle(crop, (8, 8), (220, 36), (17, 17, 17), -1)
        cv2.putText(crop, label, (16, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (250, 250, 250), 1, cv2.LINE_AA)
        crops.append(crop)

    cv2.imwrite(str(out_seam_path), np.hstack(crops), [int(cv2.IMWRITE_JPEG_QUALITY), 93])
    return True


def stitch_scans(
    source_paths: list[Path],
    out_48bit: Path,
    out_preview: Path,
    out_seam: Path,
) -> dict[str, Any]:
    """Stitch 2 or more flatbed scan files in native 48-bit RGB, saving full PNG + preview + 1:1 seam strip."""
    if len(source_paths) < 2:
        raise ValueError("Mindestens 2 Scans zum Zusammenfügen erforderlich.")

    loaded = []
    for p in source_paths:
        im = cv2.imread(str(p), cv2.IMREAD_UNCHANGED)
        if im is None:
            raise RuntimeError(f"Konnte Scan nicht laden: {p.name}")
        loaded.append((p.name, im))

    # Iterative stitching: start with first scan and attach each remaining scan
    current = loaded[0][1]
    remaining = loaded[1:]
    pair_stats: list[dict[str, Any]] = []
    last_overlap: np.ndarray | None = None
    last_diff: np.ndarray | None = None

    while remaining:
        matched_idx = None
        last_err = None
        for idx, (name, cand) in enumerate(remaining):
            try:
                stitched, ov, diff, st = stitch_two_arrays(current, cand)
                current = stitched
                last_overlap = ov
                last_diff = diff
                st["attached"] = name
                pair_stats.append(st)
                matched_idx = idx
                break
            except Exception as exc:
                last_err = f"{name}: {exc}"
        if matched_idx is None:
            raise RuntimeError(f"Scan konnte nicht ausgerichtet werden ({last_err})")
        remaining.pop(matched_idx)

    out_48bit.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_48bit), current, [int(cv2.IMWRITE_PNG_COMPRESSION), 3])

    out_h, out_w = current.shape[:2]
    out_8 = (current >> 8).astype(np.uint8) if current.dtype == np.uint16 else current

    scale_prev = min(1.0, 1800.0 / float(max(out_w, out_h)))
    prev = cv2.resize(out_8, (max(1, int(out_w * scale_prev)), max(1, int(out_h * scale_prev))), interpolation=cv2.INTER_AREA)
    cv2.imwrite(str(out_preview), prev, [int(cv2.IMWRITE_JPEG_QUALITY), 92])

    has_seam = False
    if last_overlap is not None and last_diff is not None:
        has_seam = _render_seam_strip(out_8, last_overlap, last_diff, out_seam)

    first_st = pair_stats[-1] if pair_stats else {}
    return {
        "source_count": len(source_paths),
        "sources": [p.name for p in source_paths],
        "output_width": out_w,
        "output_height": out_h,
        "bit_depth": "48-bit RGB" if current.dtype == np.uint16 else "24-bit RGB",
        "out_48bit_mb": round(out_48bit.stat().st_size / (1024 * 1024), 1),
        "angle_deg": first_st.get("angle_deg"),
        "median_error_px": first_st.get("median_error_px"),
        "inliers": first_st.get("inliers"),
        "has_seam_preview": has_seam,
        "steps": pair_stats,
    }
