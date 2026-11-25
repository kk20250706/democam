"""把 config.yaml 里的分辨率、Bayer8、90fps、曝光和 Action 帧同步写进相机并保存。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.settings import load_config  # noqa: E402


def main() -> None:
    from hgrabber_sdk import HikCamera, list_devices

    cfg = load_config()["camera"]
    action = cfg.get("action") or {}
    devices = list_devices()
    if not devices:
        raise SystemExit("没有发现相机")

    wanted = [w for w in (cfg.get("devices") or []) if w]
    chosen = []
    for dev in devices:
        blob = " ".join(
            [
                getattr(dev, "serial_number", "") or "",
                getattr(dev, "ip_address", "") or "",
                getattr(dev, "user_defined_name", "") or "",
            ]
        )
        if not wanted or any(w in blob for w in wanted):
            chosen.append(dev)
    chosen = chosen[: max(1, int(cfg.get("count", 1)))]
    print(f"配置 {len(chosen)} 台相机")

    for i, dev in enumerate(chosen):
        ip = getattr(dev, "ip_address", None) or ""
        serial = getattr(dev, "serial_number", "") or ""
        print(f"- {getattr(dev, 'model_name', '')} {serial} {ip}")
        selector = str(cfg.get("trigger_selector") or "FrameBurstStart")
        builder = (
            HikCamera.builder(f"cam{i}")
            .pixel_format(str(cfg.get("pixel_format", "BayerGB8")))
            .roi(int(cfg["width"]), int(cfg["height"]))
            .exposure_us(float(cfg.get("exposure_us", 7000)))
            .gain(float(cfg.get("gain", 0)))
            .frame_rate(float(cfg.get("fps", 90)))
        )
        if str(cfg.get("sync_mode", "software")).lower() == "action":
            builder = builder.action_trigger(
                device_key=int(action.get("device_key", 1)),
                group_key=int(action.get("group_key", 1)),
                group_mask=int(action.get("group_mask", 1)),
                broadcast_address=str(action.get("broadcast_address") or "192.168.0.255"),
                ack_timeout_ms=int(action.get("ack_timeout_ms", 50)),
                selector=selector,
            )
        else:
            builder = builder.software_trigger(selector=selector)
        builder = builder.gige(ip) if ip else builder.address(serial)
        cam = HikCamera(builder.build())
        cam.open()
        try:
            for key, value in (
                ("ExposureAuto", "Off"),
                ("GainAuto", "Off"),
                ("AcquisitionFrameRateEnable", True),
            ):
                try:
                    cam.set_feature(key, value, required=False)
                except Exception as exc:
                    print(f"  skip {key}: {exc}")

            for key, value in (
                ("ActionDeviceKey", int(action.get("device_key", 1))),
                ("ActionGroupKey", int(action.get("group_key", 1))),
                ("ActionGroupMask", int(action.get("group_mask", 1))),
            ):
                try:
                    cam.set_feature(key, value, required=False)
                except Exception as exc:
                    print(f"  skip {key}: {exc}")

            try:
                cam.set_feature("UserSetSelector", "UserSet1")
                cam._api.MV_CC_SetCommandValue("UserSetSave")
                cam.set_feature("UserSetDefault", "UserSet1")
                print("  已保存到 UserSet1，并设为开机默认")
            except Exception as exc:
                print(f"  参数已写入，但未能保存 UserSet: {exc}")

            print(
                "  读回:",
                "PixelFormat=", cam.get_enum_symbol("PixelFormat", required=False),
                "Width=", cam.get_int("Width", required=False),
                "Height=", cam.get_int("Height", required=False),
                "Exposure=", cam.get_float("ExposureTime", required=False),
                "FPS=", cam.get_float("AcquisitionFrameRate", required=False),
                "Trigger=", cam.get_enum_symbol("TriggerMode", required=False),
                cam.get_enum_symbol("TriggerSource", required=False),
            )
        finally:
            cam.close()


if __name__ == "__main__":
    main()
