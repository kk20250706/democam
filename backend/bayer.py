from __future__ import annotations

import cv2
import numpy as np

# MVS/GenICam 与 OpenCV 对 Bayer 名称的参照方向相反。
# 若直接同名映射，红、蓝通道会互换（现场表现为白色发青）。
_BAYER_MAP = {
    "BayerRG8": cv2.COLOR_BayerBG2BGR,
    "BayerRG": cv2.COLOR_BayerBG2BGR,
    "BayerGB8": cv2.COLOR_BayerGR2BGR,
    "BayerGB": cv2.COLOR_BayerGR2BGR,
    "BayerGR8": cv2.COLOR_BayerGB2BGR,
    "BayerGR": cv2.COLOR_BayerGB2BGR,
    "BayerBG8": cv2.COLOR_BayerRG2BGR,
    "BayerBG": cv2.COLOR_BayerRG2BGR,
}


def demosaic(raw: np.ndarray, pixel_format: str) -> np.ndarray:
    """Bayer8 / Mono / BGR → BGR uint8."""
    if raw.ndim == 3 and raw.shape[2] == 3:
        return raw
    if raw.ndim != 2:
        raise ValueError(f"unexpected frame shape: {raw.shape}")

    key = pixel_format.replace("Packed", "")
    code = None
    for name, cvt in _BAYER_MAP.items():
        if name.lower() in key.lower():
            code = cvt
            break
    if code is None:
        # Mono 或未知：复制成伪彩色便于预览
        return cv2.cvtColor(raw, cv2.COLOR_GRAY2BGR)
    return cv2.cvtColor(raw, code)


def encode_jpeg(bgr: np.ndarray, quality: int = 75) -> bytes:
    ok, buf = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    if not ok:
        raise RuntimeError("JPEG encode failed")
    return buf.tobytes()
