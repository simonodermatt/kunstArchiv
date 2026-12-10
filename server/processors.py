"""Artwork image processing pipelines:
1. Solargrafie 48-bit/8-bit inversion + percentile stretch + LAB CLAHE -> 04_invertiert/
2. Cyanotypie negative foil (grayscale + invert + contrast 1.4 + horizontal mirror) -> 05_Folien/
"""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageEnhance, ImageOps

Image.MAX_IMAGE_PIXELS = 600_000_000


def _unique_dest(directory: Path, stem: str, ext: str) -> Path:
    """Return a non-colliding file path inside directory (never overwrites)."""
    directory.mkdir(parents=True, exist_ok=True)
    candidate = directory / f"{stem}{ext}"
    idx = 2
    while candidate.exists():
        candidate = directory / f"{stem}_{idx}{ext}"
        idx += 1
    return candidate


def process_solargrafie_invert(source_path: Path, output_dir: Path, base_stem: str | None = None) -> Path:
    """Run the 48-bit/8-bit Solargrafie inversion pipeline (OpenCV + NumPy) and save to 04_invertiert/."""
    import cv2
    import numpy as np

    if not source_path.is_file():
        raise FileNotFoundError(f"Quelldatei nicht gefunden: {source_path.name}")

    # 1. Load unchanged (critical for 48-bit / 16-bit-per-channel TIFFs)
    img = cv2.imread(str(source_path), cv2.IMREAD_UNCHANGED)
    if img is None:
        raise ValueError(f"Bild konnte nicht mit OpenCV geladen werden: {source_path.name}")

    # 2. Normalize channel count to RGB
    if len(img.shape) == 2:
        img_rgb = cv2.cvtColor(img, cv2.COLOR_GRAY2RGB)
    elif img.shape[2] == 4:
        img_bgr = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
        img_rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
    else:
        img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)

    is_16bit = img_rgb.dtype == np.uint16
    max_val = 65535.0 if is_16bit else 255.0

    # 3. Invert negative to positive in native bit depth
    if is_16bit:
        inverted_img = 65535 - img_rgb
    else:
        inverted_img = cv2.bitwise_not(img_rgb)

    # 4. Per-channel 2–98% percentile stretch in original bit depth
    def stretch_channel(channel: "np.ndarray", lower_p: float = 2.0, upper_p: float = 98.0) -> "np.ndarray":
        min_p = float(np.percentile(channel, lower_p))
        max_p = float(np.percentile(channel, upper_p))
        if max_p == min_p:
            return channel.astype(np.float32)
        stretched = np.clip((channel.astype(np.float32) - min_p) * (max_val / (max_p - min_p)), 0.0, max_val)
        return stretched.astype(np.float32)

    r, g, b = cv2.split(inverted_img)
    r_s = stretch_channel(r)
    g_s = stretch_channel(g)
    b_s = stretch_channel(b)
    enhanced_img = cv2.merge((r_s, g_s, b_s))

    # 5. Convert to 8-bit for LAB CLAHE & JPEG export
    if is_16bit:
        enhanced_8bit = np.clip(enhanced_img / 256.0, 0, 255).astype(np.uint8)
    else:
        enhanced_8bit = np.clip(enhanced_img, 0, 255).astype(np.uint8)

    # 6. Local contrast enhancement in LAB space
    lab = cv2.cvtColor(enhanced_8bit, cv2.COLOR_RGB2LAB)
    l_chan, a_chan, b_chan = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=1.5, tileGridSize=(8, 8))
    cl = clahe.apply(l_chan)
    final_img = cv2.cvtColor(cv2.merge((cl, a_chan, b_chan)), cv2.COLOR_LAB2RGB)

    # 7. Save high-quality JPEG without overwriting existing outputs
    stem = f"{base_stem or source_path.stem}_invertiert"
    dest = _unique_dest(output_dir, stem, ".jpg")
    ok = cv2.imwrite(
        str(dest),
        cv2.cvtColor(final_img, cv2.COLOR_RGB2BGR),
        [int(cv2.IMWRITE_JPEG_QUALITY), 95],
    )
    if not ok or not dest.is_file():
        raise OSError("Invertiertes Bild konnte nicht gespeichert werden.")
    return dest


def process_cyanotypie_foil(source_path: Path, output_dir: Path) -> Path:
    """Create a Cyanotypie contact-print negative foil (grayscale -> invert -> contrast 1.4 -> mirror) in 05_Folien/."""
    if not source_path.is_file():
        raise FileNotFoundError(f"Quelldatei nicht gefunden: {source_path.name}")

    with Image.open(source_path) as raw_img:
        img = ImageOps.exif_transpose(raw_img)
        if img.mode.startswith("I;16") or img.mode == "I":
            img = img.convert("I").point(lambda p: p * (1.0 / 256.0)).convert("L")
        else:
            img = img.convert("L")

        img = ImageOps.invert(img)
        img = ImageEnhance.Contrast(img).enhance(1.4)
        img = ImageOps.mirror(img)

        ext = source_path.suffix.lower()
        if ext not in (".jpg", ".jpeg", ".png", ".tif", ".tiff"):
            ext = ".jpg"

        dest = _unique_dest(output_dir, f"negativ_{source_path.stem}", ext)
        save_kwargs = {"quality": 100} if ext in (".jpg", ".jpeg") else {}
        img.save(dest, **save_kwargs)

    return dest
