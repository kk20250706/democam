"""单相机 1280x1024 Bayer8、MVS 软件触发 90Hz 极限帧率测试。"""
from __future__ import annotations

import argparse
import ctypes
import json
import time
from typing import Any

from hgrabber_sdk import HikCamera, list_devices


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--duration", type=float, default=5.0)
    parser.add_argument(
        "--exposures",
        type=float,
        nargs="+",
        default=[100.0, 1000.0, 3000.0, 8287.0],
    )
    args = parser.parse_args()

    devices = []
    for attempt in range(5):
        devices = list_devices()
        if devices:
            break
        if attempt < 4:
            time.sleep(1.0)
    if not devices:
        raise SystemExit("没有发现相机")
    dev = devices[0]
    ip = getattr(dev, "ip_address", None) or ""
    serial = getattr(dev, "serial_number", "") or ""

    builder = (
        HikCamera.builder("fps-test")
        .pixel_format("BayerGB8")
        .roi(1280, 1024)
        .exposure_us(float(args.exposures[0]))
        .gain(13.57)
        .frame_rate(90.0)
        .software_trigger(selector="FrameBurstStart")
        .polling()
        .stream(start_on_open=False)
    )
    builder = builder.gige(str(ip)) if ip else builder.address(serial)
    cam = HikCamera(builder.build())

    # 注册 Ex2 原生回调前，不能让 hgrabber 选择 polling 取帧模式。
    cam._configure_stream = lambda: None
    cam.open()
    frame_count = 0
    first_frame_id = 0
    last_frame_id = 0
    active = False

    mv = cam._mv
    callback_type = ctypes.CFUNCTYPE(
        None,
        ctypes.POINTER(mv.MV_FRAME_OUT),
        ctypes.c_void_p,
        ctypes.c_bool,
    )

    def on_frame(frame_ptr: Any, user: Any, auto_free: bool) -> None:
        nonlocal frame_count, first_frame_id, last_frame_id
        del user, auto_free
        if not active:
            return
        frame_id = int(frame_ptr.contents.stFrameInfo.nFrameNum)
        if frame_count == 0:
            first_frame_id = frame_id
        last_frame_id = frame_id
        frame_count += 1

    callback = callback_type(on_frame)
    fn = mv.MvCamCtrldll.MV_CC_RegisterImageCallBackEx2
    fn.argtypes = (
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_bool,
    )
    fn.restype = ctypes.c_uint
    ret = int(fn(cam._api.handle, callback, None, True))
    if ret != 0:
        cam.close()
        raise SystemExit(f"注册回调失败: 0x{ret:08x}")

    results: list[dict[str, Any]] = []
    try:
        try:
            cam.set_feature("AcquisitionBurstFrameCount", 1)
        except Exception:
            pass
        cam.start_grabbing()
        for exposure_us in args.exposures:
            cam.set_feature("ExposureAuto", "Off")
            cam.set_feature("ExposureTime", float(exposure_us))
            frame_count = 0
            first_frame_id = 0
            last_frame_id = 0
            trigger_success = 0
            trigger_errors = 0
            active = True
            started = time.perf_counter()
            deadline = started + float(args.duration)
            next_tick = started
            while time.perf_counter() < deadline:
                now = time.perf_counter()
                if now < next_tick:
                    time.sleep(min(0.001, next_tick - now))
                    continue
                try:
                    cam.trigger_software()
                    trigger_success += 1
                except Exception:
                    trigger_errors += 1
                next_tick += 1.0 / 90.0
                if next_tick < now - 1.0 / 90.0:
                    next_tick = now + 1.0 / 90.0
            elapsed = time.perf_counter() - started
            time.sleep(0.2)
            active = False
            resulting = cam.get_float("ResultingFrameRate", required=False)
            results.append(
                {
                    "exposure_us": exposure_us,
                    "elapsed_sec": round(elapsed, 3),
                    "triggers_ok": trigger_success,
                    "trigger_errors": trigger_errors,
                    "frames_received": frame_count,
                    "measured_fps": round(frame_count / elapsed, 3),
                    "first_frame_id": first_frame_id,
                    "last_frame_id": last_frame_id,
                    "resulting_frame_rate": resulting,
                }
            )
    finally:
        active = False
        cam.close()

    print(
        json.dumps(
            {
                "camera": {
                    "model": getattr(dev, "model_name", "") or "",
                    "serial": serial,
                    "ip": str(ip),
                },
                "target": {
                    "width": 1280,
                    "height": 1024,
                    "pixel_format": "BayerGB8",
                    "trigger": "MVS TriggerSoftware",
                    "fps": 90,
                },
                "results": results,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
