from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.yaml"


def load_config() -> dict[str, Any]:
    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def save_config(cfg: dict[str, Any]) -> None:
    with CONFIG_PATH.open("w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)


def recordings_dir(cfg: dict[str, Any] | None = None) -> Path:
    cfg = cfg or load_config()
    path = ROOT / cfg.get("recording", {}).get("dir", "recordings")
    path.mkdir(parents=True, exist_ok=True)
    return path


# 90fps 曝光推荐说明（供 API / 页面展示）
EXPOSURE_ADVICE = {
    "recommended_us": 7000,
    "min_us": 100,
    "max_us_at_90fps": 10000,
    "frame_period_us": 11111,
    "rationale": (
        "90fps 帧周期约 11111μs。Bayer8 @1280x1024 经 GigE 传输需留出读出与带宽余量，"
        "建议曝光 5000~8000μs，默认 7000μs。"
        "室内偏暗可提高 Gain(0~10)；强光或运动模糊则降到 2000~4000μs。"
        "曝光勿长期超过 10000μs，否则极易掉帧。"
    ),
}
