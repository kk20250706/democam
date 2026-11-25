from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np


class DualRecorder:
    """双路同步录像：每路一个 VideoWriter。"""

    def __init__(
        self,
        root: Path,
        width: int,
        height: int,
        fps: float,
        container: str = "avi_mjpg",
        cam_names: list[str] | None = None,
        meta_extra: dict[str, Any] | None = None,
    ) -> None:
        self.root = root
        self.width = width
        self.height = height
        self.fps = fps
        self.container = container
        self.cam_names = cam_names or ["cam0", "cam1"]
        self.meta_extra = meta_extra or {}
        self.session_dir: Path | None = None
        self._writers: dict[str, cv2.VideoWriter] = {}
        self._counts: dict[str, int] = {}
        self._lock = threading.Lock()
        self._started_at: float | None = None
        self._ended_at: float | None = None
        self.active = False

    def start(self) -> Path:
        with self._lock:
            if self.active:
                raise RuntimeError("already recording")
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            self.session_dir = self.root / stamp
            self.session_dir.mkdir(parents=True, exist_ok=True)

            for name in self.cam_names:
                if self.container == "mp4_h264":
                    path = self.session_dir / f"{name}.mp4"
                    writer = self._open_ffmpeg_writer(path)
                    self._writers[name] = writer
                    self._counts[name] = 0
                    continue
                fourcc, ext = self._codec()
                path = self.session_dir / f"{name}{ext}"
                writer = cv2.VideoWriter(
                    str(path), fourcc, float(self.fps), (self.width, self.height)
                )
                if not writer.isOpened():
                    self._close_writers()
                    raise RuntimeError(f"cannot open video writer: {path}")
                self._writers[name] = writer
                self._counts[name] = 0

            # ffmpeg 在收到第一帧时才完成编码器初始化；以第一帧实际写入时间
            # 作为录像起点，避免元数据凭空多出约 1~2 秒。
            self._started_at = None
            self._ended_at = None
            self.active = True
            self._write_meta(status="recording")
            return self.session_dir

    def write(self, cam_name: str, bgr: np.ndarray) -> None:
        with self._lock:
            if not self.active:
                return
            writer = self._writers.get(cam_name)
            if writer is None:
                return
            if bgr.shape[1] != self.width or bgr.shape[0] != self.height:
                bgr = cv2.resize(bgr, (self.width, self.height), interpolation=cv2.INTER_AREA)
            if isinstance(writer, subprocess.Popen):
                if writer.poll() is not None or writer.stdin is None:
                    raise RuntimeError(f"{cam_name}: ffmpeg 录像进程已退出")
                frame = np.ascontiguousarray(bgr, dtype=np.uint8)
                writer.stdin.write(memoryview(frame).cast("B"))
            else:
                writer.write(bgr)
            if self._started_at is None:
                self._started_at = time.time()
            self._counts[cam_name] = self._counts.get(cam_name, 0) + 1

    def stop(self) -> dict[str, Any]:
        with self._lock:
            if not self.active:
                return {"ok": False, "message": "not recording"}
            self._ended_at = time.time()
            self._close_writers()
            self.active = False
            playback_files = {
                name: f"{name}.mp4"
                for name in self.cam_names
                if self.session_dir and (self.session_dir / f"{name}.mp4").exists()
            }
            transcode_errors: dict[str, str] = {}
            if not playback_files:
                playback_files, transcode_errors = self._transcode_for_web()
            self.meta_extra["playback_files"] = playback_files
            if transcode_errors:
                self.meta_extra["transcode_errors"] = transcode_errors
            meta = self._write_meta(status="completed")
            return meta

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "active": self.active,
                "session": self.session_dir.name if self.session_dir else None,
                "frames": dict(self._counts),
                "elapsed_sec": (time.time() - self._started_at) if self._started_at and self.active else 0,
            }

    def _codec(self) -> tuple[int, str]:
        if self.container == "mp4":
            return cv2.VideoWriter_fourcc(*"mp4v"), ".mp4"
        return cv2.VideoWriter_fourcc(*"MJPG"), ".avi"

    def _open_ffmpeg_writer(self, path: Path) -> subprocess.Popen[bytes]:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("未找到 ffmpeg，无法写入浏览器兼容的 H.264 MP4")
        command = [
            ffmpeg,
            "-y",
            "-loglevel",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-video_size",
            f"{self.width}x{self.height}",
            "-framerate",
            f"{self.fps:.6f}",
            "-i",
            "pipe:0",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "21",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(path),
        ]
        return subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def _close_writers(self) -> None:
        for w in self._writers.values():
            try:
                if isinstance(w, subprocess.Popen):
                    if w.stdin is not None:
                        w.stdin.close()
                    w.wait(timeout=60)
                else:
                    w.release()
            except Exception:
                if isinstance(w, subprocess.Popen) and w.poll() is None:
                    w.kill()
        self._writers.clear()

    def _transcode_for_web(self) -> tuple[dict[str, str], dict[str, str]]:
        """把高兼容性的采集 AVI 转成浏览器可直接播放的 H.264 MP4。"""
        if self.session_dir is None:
            return {}, {}
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return {}, {"ffmpeg": "未找到 ffmpeg，保留 AVI 原始录像"}

        playback_files: dict[str, str] = {}
        errors: dict[str, str] = {}
        for name in self.cam_names:
            source = self.session_dir / f"{name}.avi"
            if not source.exists():
                continue
            output = self.session_dir / f"{name}.mp4"
            command = [
                ffmpeg,
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(source),
                "-an",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-crf",
                "21",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(output),
            ]
            try:
                result = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=300,
                    check=False,
                )
                if result.returncode == 0 and output.exists():
                    playback_files[name] = output.name
                else:
                    errors[name] = (result.stderr or "ffmpeg 转码失败").strip()
            except Exception as exc:
                errors[name] = str(exc)
        return playback_files, errors

    def _write_meta(self, status: str) -> dict[str, Any]:
        assert self.session_dir is not None
        meta = {
            "status": status,
            "session": self.session_dir.name,
            "fps": self.fps,
            "width": self.width,
            "height": self.height,
            "container": self.container,
            "cameras": self.cam_names,
            "frames": dict(self._counts),
            "started_at": self._started_at,
            "ended_at": self._ended_at if status == "completed" else None,
            **self.meta_extra,
        }
        (self.session_dir / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return meta
