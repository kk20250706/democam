from __future__ import annotations

import ctypes
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from backend.bayer import demosaic, encode_jpeg
from backend.network_util import guess_broadcast
from backend.recorder import DualRecorder
from backend.settings import EXPOSURE_ADVICE, load_config, recordings_dir

BAYER_CANDIDATES = ["BayerRG8", "BayerGB8", "BayerGR8", "BayerBG8"]


@dataclass
class CamState:
    name: str
    connected: bool = False
    serial: str = ""
    model: str = ""
    ip: str = ""
    pixel_format: str = ""
    last_frame_id: int = 0
    fps_measured: float = 0.0
    error: str = ""


@dataclass
class ServiceStatus:
    running: bool = False
    sync_enabled: bool = False
    sync_mode: str = "action"
    mock: bool = False
    recording: bool = False
    cameras: list[CamState] = field(default_factory=list)
    exposure_us: float = 7000
    fps_target: float = 90
    message: str = ""


class CameraService:
    """双相机管理：Bayer8 / 90fps / Action Command 帧同步 / 预览 / 录像。"""

    def __init__(self) -> None:
        self.cfg = load_config()
        self.status = ServiceStatus()
        self._lock = threading.RLock()
        self._group = None
        self._cameras: dict[str, Any] = {}
        self._pixel_formats: dict[str, str] = {}
        self._preview: dict[str, bytes] = {}
        self._frame_counters: dict[str, int] = {}
        self._fps_windows: dict[str, deque[float]] = {}
        self._recorder: DualRecorder | None = None
        self._sync_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._preview_last = 0.0
        self._mock_size = (1280, 1024)
        self._sdk_callbacks: dict[str, Any] = {}

    def start(self) -> ServiceStatus:
        with self._lock:
            if self.status.running:
                return self.get_status()
            self.cfg = load_config()
            mock = bool(self.cfg.get("mock", False))
            try:
                if mock:
                    self._start_mock()
                else:
                    self._start_real()
                self.status.running = True
                self.status.mock = mock
                self._stop_event.clear()
                self._sync_thread = threading.Thread(
                    target=self._sync_loop, name="frame-sync", daemon=True
                )
                self._sync_thread.start()
            except Exception as e:
                self._cleanup()
                self.status.message = str(e)
                raise
            return self.get_status()

    def stop(self) -> ServiceStatus:
        with self._lock:
            self._stop_event.set()
            if self.status.recording:
                self.stop_recording()
            if self._sync_thread and self._sync_thread.is_alive():
                self._sync_thread.join(timeout=2.0)
            self._cleanup()
            self.status.running = False
            self.status.sync_enabled = False
            self.status.message = "已停止"
            return self.get_status()

    def get_status(self) -> ServiceStatus:
        with self._lock:
            rec = self._recorder.status() if self._recorder else {"active": False}
            self.status.recording = bool(rec.get("active"))
            return ServiceStatus(
                running=self.status.running,
                sync_enabled=self.status.sync_enabled,
                sync_mode=self.status.sync_mode,
                mock=self.status.mock,
                recording=self.status.recording,
                cameras=list(self.status.cameras),
                exposure_us=self.status.exposure_us,
                fps_target=self.status.fps_target,
                message=self.status.message,
            )

    def status_dict(self) -> dict[str, Any]:
        st = self.get_status()
        rec = self._recorder.status() if self._recorder else {}
        return {
            "running": st.running,
            "sync_enabled": st.sync_enabled,
            "sync_mode": st.sync_mode,
            "mock": st.mock,
            "recording": st.recording,
            "recording_detail": rec,
            "exposure_us": st.exposure_us,
            "fps_target": st.fps_target,
            "message": st.message,
            "exposure_advice": EXPOSURE_ADVICE,
            "cameras": [
                {
                    "name": c.name,
                    "connected": c.connected,
                    "serial": c.serial,
                    "model": c.model,
                    "ip": c.ip,
                    "pixel_format": c.pixel_format,
                    "fps_measured": round(c.fps_measured, 2),
                    "last_frame_id": c.last_frame_id,
                    "error": c.error,
                }
                for c in st.cameras
            ],
        }

    def start_recording(self) -> dict[str, Any]:
        with self._lock:
            if not self.status.running:
                raise RuntimeError("请先启动相机")
            if self.status.recording:
                raise RuntimeError("已在录像中")
            cam_cfg = self.cfg.get("camera", {})
            names = [c.name for c in self.status.cameras] or ["cam0", "cam1"]
            target_fps = float(cam_cfg.get("fps", 90))
            measured_fps = [
                float(c.fps_measured) for c in self.status.cameras if c.fps_measured > 1.0
            ]
            # VideoWriter 的 fps 是回放时间基准，不能在实际收帧约 45fps 时仍写 90，
            # 否则录像会以约 2 倍速播放。相机仍按 target_fps 持续触发。
            recording_fps = min(measured_fps) if measured_fps else target_fps
            recording_fps = max(1.0, min(target_fps, recording_fps))
            self._recorder = DualRecorder(
                root=recordings_dir(self.cfg),
                width=int(cam_cfg.get("width", 1280)),
                height=int(cam_cfg.get("height", 1024)),
                fps=recording_fps,
                container=self.cfg.get("recording", {}).get("container", "avi_mjpg"),
                cam_names=names,
                meta_extra={
                    "sync_mode": self.status.sync_mode,
                    "sync_enabled": self.status.sync_enabled,
                    "exposure_us": self.status.exposure_us,
                    "pixel_format": cam_cfg.get("pixel_format"),
                    "target_fps": target_fps,
                    "measured_fps_at_start": {
                        c.name: round(float(c.fps_measured), 3)
                        for c in self.status.cameras
                    },
                },
            )
            session = self._recorder.start()
            self.status.recording = True
            return {"ok": True, "session": session.name, "path": str(session)}

    def stop_recording(self) -> dict[str, Any]:
        with self._lock:
            if not self._recorder:
                return {"ok": False, "message": "未在录像"}
            meta = self._recorder.stop()
            self._recorder = None
            self.status.recording = False
            return {"ok": True, **meta}

    def get_preview_jpeg(self, cam_name: str) -> bytes | None:
        with self._lock:
            return self._preview.get(cam_name)

    def list_preview_names(self) -> list[str]:
        with self._lock:
            return [c.name for c in self.status.cameras]

    def _start_real(self) -> None:
        try:
            from hgrabber_sdk import HikCamera, HikCameraGroup, list_devices
            from hgrabber_sdk.errors import HikSdkLoadError
        except ImportError as e:
            raise RuntimeError(f"缺少 hgrabber-sdk: {e}") from e

        cam_cfg = self.cfg.get("camera", {})
        sync_mode = str(cam_cfg.get("sync_mode", "action")).lower()
        width = int(cam_cfg.get("width", 1280))
        height = int(cam_cfg.get("height", 1024))
        fps = float(cam_cfg.get("fps", 90))
        exposure = float(cam_cfg.get("exposure_us", EXPOSURE_ADVICE["recommended_us"]))
        gain = float(cam_cfg.get("gain", 0.0))
        preferred_pf = str(cam_cfg.get("pixel_format", "BayerRG8"))
        action_cfg = cam_cfg.get("action", {}) or {}
        broadcast = guess_broadcast(action_cfg.get("broadcast_address") or "")

        try:
            # USB 网卡或 MVS GigE 过滤驱动刚恢复时，第一次广播枚举偶尔为空。
            devices = []
            for attempt in range(5):
                devices = list_devices()
                if len(devices) >= max(1, int(cam_cfg.get("count", 1))):
                    break
                if attempt < 4:
                    time.sleep(1.0)
        except HikSdkLoadError as e:
            raise RuntimeError(
                "未检测到海康 MVS 运行时（MvCameraControl.dll）。"
                "请安装 MVS：https://www.hikrobotics.com/cn/machinevision/service/download "
                f"| 原始错误: {e}"
            ) from e
        except Exception as e:
            raise RuntimeError(f"枚举相机失败: {e}") from e

        need = max(1, int(cam_cfg.get("count", 1)))
        if len(devices) < need:
            raise RuntimeError(
                f"需要 {need} 台相机，当前仅发现 {len(devices)} 台。"
                "请确认 POE/交换机供电、网线连通，并且有线网卡与相机同网段"
                "（当前相机在 192.168.0.x，可管理员运行 scripts/setup_camera_network.ps1）。"
            )

        selected = self._select_devices(devices, cam_cfg.get("devices") or [], limit=need)
        formats_to_try = [preferred_pf] + [f for f in BAYER_CANDIDATES if f != preferred_pf]
        last_err: Exception | None = None
        group = None
        states: list[CamState] = []
        used_pf = preferred_pf

        for pf in formats_to_try:
            builders = []
            states = []
            for i, dev in enumerate(selected):
                name = f"cam{i}"
                serial = getattr(dev, "serial_number", "") or ""
                ip = getattr(dev, "ip_address", None) or ""
                model = getattr(dev, "model_name", "") or ""
                b = (
                    HikCamera.builder(name)
                    .pixel_format(pf)
                    .roi(width, height)
                    .exposure_us(exposure)
                    .gain(gain)
                    .frame_rate(fps)
                    # 使用 MVS Ex2 原生回调；关闭 hgrabber 的自动起流。
                    .polling()
                    .stream(start_on_open=False)
                )
                if ip:
                    b = b.gige(str(ip))
                else:
                    b = b.address(serial)

                selector = str(cam_cfg.get("trigger_selector") or "FrameBurstStart")
                if sync_mode == "action":
                    b = b.action_trigger(
                        device_key=int(action_cfg.get("device_key", 1)),
                        group_key=int(action_cfg.get("group_key", 1)),
                        group_mask=int(action_cfg.get("group_mask", 1)),
                        broadcast_address=broadcast,
                        ack_timeout_ms=int(action_cfg.get("ack_timeout_ms", 50)),
                        selector=selector,
                    )
                elif sync_mode == "software":
                    b = b.software_trigger(selector=selector)
                else:
                    b = b.continuous()

                builders.append(b.build())
                states.append(
                    CamState(
                        name=name,
                        connected=False,
                        serial=serial,
                        model=model,
                        ip=str(ip),
                        pixel_format=pf,
                    )
                )

            try:
                group = HikCameraGroup(builders)
                # hgrabber 的 polling 初始化会选定“主动取帧”模式，之后无法注册
                # MVS Ex2 回调。这里只保留传输配置，跳过 polling 流配置。
                for cam in group.cameras.values():
                    cam._configure_stream = lambda: None
                group.open_all()
                for name, cam in group.cameras.items():
                    self._apply_features(
                        cam, width, height, fps, exposure, gain, pf, sync_mode, action_cfg
                    )
                    self._pixel_formats[name] = pf
                    self._register_mvs_callback(cam, name)
                    cam.start_grabbing()
                used_pf = pf
                for st in states:
                    st.pixel_format = pf
                    st.connected = True
                break
            except Exception as e:
                last_err = e
                try:
                    if group is not None:
                        group.close_all()
                except Exception:
                    pass
                group = None
        else:
            raise RuntimeError(f"打开相机失败（Bayer8）: {last_err}")

        self._group = group
        self._cameras = dict(group.cameras)
        self.status.cameras = states
        self.status.sync_mode = sync_mode
        self.status.sync_enabled = sync_mode in ("action", "software")
        self.status.exposure_us = exposure
        self.status.fps_target = fps
        self.status.message = (
            f"帧同步已启用 ({sync_mode.upper()}) | {used_pf} {width}x{height}@{fps}fps | "
            f"曝光 {exposure}μs | broadcast={broadcast}"
        )

    def _select_devices(self, devices: list[Any], wanted: list[str], limit: int = 1) -> list[Any]:
        wanted = [w for w in wanted if w]
        if not wanted:
            return list(devices)[:limit]
        selected = []
        for w in wanted[:limit]:
            match = next(
                (
                    d
                    for d in devices
                    if w in (getattr(d, "serial_number", "") or "")
                    or w in (getattr(d, "ip_address", "") or "")
                    or w == (getattr(d, "user_defined_name", "") or "")
                ),
                None,
            )
            if match is None:
                raise RuntimeError(f"未找到指定相机: {w}")
            selected.append(match)
        return selected

    def _apply_features(
        self,
        cam: Any,
        width: int,
        height: int,
        fps: float,
        exposure: float,
        gain: float,
        pf: str,
        sync_mode: str,
        action_cfg: dict[str, Any],
    ) -> None:
        pairs = [
            ("PixelFormat", pf),
            ("Width", width),
            ("Height", height),
            ("ExposureTime", exposure),
            ("ExposureAuto", "Off"),
            ("Gain", gain),
            ("GainAuto", "Off"),
            ("AcquisitionFrameRateEnable", True),
            ("AcquisitionFrameRate", fps),
            ("BalanceWhiteAuto", "Off"),
        ]
        for key, value in pairs:
            try:
                cam.set_feature(key, value)
            except Exception:
                continue
        # 这台相机默认蓝增益偏高、红增益偏低，室内光会发青。按中性灰测得的比例拉回。
        wb = (self.cfg.get("camera") or {}).get("white_balance") or {}
        for selector, key in (("Red", "red"), ("Green", "green"), ("Blue", "blue")):
            if key not in wb:
                continue
            try:
                cam.set_feature("BalanceRatioSelector", selector)
                cam.set_feature("BalanceRatio", int(wb[key]))
            except Exception:
                continue
        if sync_mode == "action":
            for key, value in [
                ("ActionDeviceKey", int(action_cfg.get("device_key", 1))),
                ("ActionGroupKey", int(action_cfg.get("group_key", 1))),
                ("ActionGroupMask", int(action_cfg.get("group_mask", 1))),
            ]:
                try:
                    cam.set_feature(key, value)
                except Exception:
                    pass

    def _register_mvs_callback(self, cam: Any, cam_name: str) -> None:
        """注册新版 MVS Ex2 回调；回调内先复制 SDK 帧，再交给业务层。"""
        from hgrabber_sdk.frames import frame_from_buffer

        mv = cam._mv
        callback_factory = ctypes.CFUNCTYPE
        callback_type = callback_factory(
            None,
            ctypes.POINTER(mv.MV_FRAME_OUT),
            ctypes.c_void_p,
            ctypes.c_bool,
        )

        def image_callback(frame_ptr: Any, user: Any, auto_free: bool) -> None:
            del user, auto_free
            try:
                sdk_frame = frame_ptr.contents
                frame = frame_from_buffer(
                    mv,
                    sdk_frame.pBufAddr,
                    sdk_frame.stFrameInfo,
                    camera_name=cam_name,
                )
                self._handle_frame(cam_name, frame)
            except Exception as exc:
                self._set_cam_error(cam_name, f"MVS callback: {exc}")

        callback = callback_type(image_callback)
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
            raise RuntimeError(f"{cam_name}: 注册 MVS Ex2 回调失败 0x{ret:08x}")
        self._sdk_callbacks[cam_name] = callback

    def _start_mock(self) -> None:
        cam_cfg = self.cfg.get("camera", {})
        w = int(cam_cfg.get("width", 1280))
        h = int(cam_cfg.get("height", 1024))
        self._mock_size = (w, h)
        self.status.cameras = [
            CamState(name="cam0", connected=True, model="MOCK-A", pixel_format="Mono8"),
            CamState(name="cam1", connected=True, model="MOCK-B", pixel_format="Mono8"),
        ]
        self.status.sync_mode = "action"
        self.status.sync_enabled = True
        self.status.exposure_us = float(cam_cfg.get("exposure_us", 7000))
        self.status.fps_target = float(cam_cfg.get("fps", 90))
        self._pixel_formats = {"cam0": "Mono8", "cam1": "Mono8"}
        self.status.message = "模拟模式已启动（帧同步逻辑演示）"

    def _sync_loop(self) -> None:
        cam_cfg = self.cfg.get("camera", {})
        fps = float(cam_cfg.get("fps", 90))
        next_tick = time.perf_counter()
        self._trigger_fail_streak = 0

        while not self._stop_event.is_set():
            exposure_us = float(self.status.exposure_us or cam_cfg.get("exposure_us") or 1000)
            # 曝光加上读出时间，避免软触发快过相机导致控制通道报断开
            safe_fps = min(fps, 1_000_000.0 / max(exposure_us + 8000.0, 4000.0))
            period = 1.0 / max(safe_fps, 1.0)
            now = time.perf_counter()
            if now < next_tick:
                time.sleep(min(0.002, next_tick - now))
                continue
            next_tick += period
            if next_tick < now - period:
                next_tick = now + period

            try:
                if self.status.mock:
                    self._mock_grab()
                else:
                    self._issue_sync_trigger()
            except Exception as e:
                self.status.message = f"同步循环异常: {e}"

    def _issue_sync_trigger(self) -> None:
        group = self._group
        if group is None:
            return
        sync_mode = self.status.sync_mode
        try:
            if sync_mode == "action":
                group.issue_action_command()
            elif sync_mode == "software":
                # 同一循环内先向全部相机发送这一拍；图像由 MVS 回调异步送回。
                group.trigger_software_all()
            self._trigger_fail_streak = 0
            if str(self.status.message).startswith("触发"):
                self.status.message = (
                    f"帧同步已启用 ({sync_mode.upper()}) | 曝光 {self.status.exposure_us:g}μs"
                )
        except Exception as e:
            self._trigger_fail_streak = getattr(self, "_trigger_fail_streak", 0) + 1
            text = str(e)
            # 0x80000211 是控制包没及时应答，画面流往往还在；连续失败才提示
            if "0x80000211" in text or "disconnect" in text.lower():
                if self._trigger_fail_streak >= 6:
                    self.status.message = "触发偏快，相机链路忙，已自动放慢"
                return
            self.status.message = f"触发失败: {e}"

    def _handle_frame(self, cam_name: str, frame: Any) -> None:
        try:
            arr, pf = self._frame_to_array(frame, cam_name)
            bgr = demosaic(arr, pf)
        except Exception as e:
            self._set_cam_error(cam_name, str(e))
            return

        now = time.time()
        win = self._fps_windows.setdefault(cam_name, deque(maxlen=90))
        win.append(now)
        measured = 0.0
        if len(win) >= 2:
            measured = (len(win) - 1) / max(win[-1] - win[0], 1e-6)
        self._frame_counters[cam_name] = self._frame_counters.get(cam_name, 0) + 1

        for st in self.status.cameras:
            if st.name == cam_name:
                st.fps_measured = measured
                st.last_frame_id = self._frame_counters[cam_name]
                st.connected = True
                st.error = ""
                break

        if self._recorder and self._recorder.active:
            self._recorder.write(cam_name, bgr)

        preview_fps = float(self.cfg.get("preview", {}).get("fps", 15))
        if now - self._preview_last >= 1.0 / max(preview_fps, 1.0) or cam_name not in self._preview:
            # 两路都更新时才推进时间戳，避免一路饿死
            try:
                jpg = encode_jpeg(bgr, int(self.cfg.get("preview", {}).get("jpeg_quality", 75)))
                # MVS StopGrabbing 会等待当前 SDK 回调返回。这里不能获取服务生命周期锁，
                # 否则 stop() 持锁关闭相机时会与回调形成死锁。
                self._preview[cam_name] = jpg
                if len(self._preview) >= max(1, len(self.status.cameras)):
                    self._preview_last = now
            except Exception:
                pass

    def _frame_to_array(self, frame: Any, cam_name: str) -> tuple[np.ndarray, str]:
        pf = self._pixel_formats.get(cam_name, "BayerRG8")
        if hasattr(frame, "raw") and isinstance(frame.raw, np.ndarray) and frame.raw.ndim == 2:
            pf = getattr(frame, "pixel_format", None) or pf
            return frame.raw, pf
        if hasattr(frame, "image") and isinstance(frame.image, np.ndarray):
            pf = getattr(frame, "pixel_format", None) or pf
            return frame.image, pf
        if isinstance(frame, np.ndarray):
            return frame, pf
        raise TypeError(f"unsupported frame type: {type(frame)}")

    def _mock_grab(self) -> None:
        w, h = self._mock_size
        if not hasattr(self, "_mock_base") or self._mock_base.shape != (h, w):
            yy = np.linspace(0, 40, h, dtype=np.float32).reshape(h, 1)
            xx = np.linspace(0, 40, w, dtype=np.float32).reshape(1, w)
            self._mock_base = (yy + xx).astype(np.uint8)
            self._mock_shift = 0
        self._mock_shift = (self._mock_shift + 3) % w
        for i, name in enumerate(["cam0", "cam1"]):
            raw = np.roll(self._mock_base, self._mock_shift + i * 17, axis=1)
            self._handle_frame(name, raw)

    def _set_cam_error(self, cam_name: str, msg: str) -> None:
        for st in self.status.cameras:
            if st.name == cam_name:
                st.error = msg
                break

    def _cleanup(self) -> None:
        group = self._group
        self._group = None
        self._cameras = {}
        self._sdk_callbacks.clear()
        if group is not None:
            try:
                group.stop_stream()
            except Exception:
                try:
                    group.stop_async()
                except Exception:
                    pass
            try:
                group.close_all()
            except Exception:
                pass


service = CameraService()
