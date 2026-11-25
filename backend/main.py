from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from backend.camera_service import service
from backend.network_util import ethernet_info
from backend.settings import EXPOSURE_ADVICE, ROOT, load_config, recordings_dir, save_config

app = FastAPI(title="Democrare Dual Camera Sync Recorder", version="1.0.0")

FRONTEND = ROOT / "frontend"


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"ok": True}


@app.get("/api/status")
def status() -> dict[str, Any]:
    return service.status_dict()


@app.get("/api/network")
def network() -> dict[str, Any]:
    return ethernet_info()


@app.get("/api/config")
def get_config() -> dict[str, Any]:
    return load_config()


@app.post("/api/config")
def update_config(body: dict[str, Any]) -> dict[str, Any]:
    cfg = load_config()
    # 浅合并常用字段
    if "camera" in body and isinstance(body["camera"], dict):
        cfg.setdefault("camera", {}).update(body["camera"])
    if "preview" in body and isinstance(body["preview"], dict):
        cfg.setdefault("preview", {}).update(body["preview"])
    if "recording" in body and isinstance(body["recording"], dict):
        cfg.setdefault("recording", {}).update(body["recording"])
    if "mock" in body:
        cfg["mock"] = bool(body["mock"])
    save_config(cfg)
    return cfg


@app.get("/api/exposure_advice")
def exposure_advice() -> dict[str, Any]:
    return EXPOSURE_ADVICE


@app.post("/api/cameras/start")
def cameras_start() -> dict[str, Any]:
    try:
        service.start()
        return service.status_dict()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.post("/api/cameras/stop")
def cameras_stop() -> dict[str, Any]:
    service.stop()
    return service.status_dict()


@app.post("/api/record/start")
def record_start() -> dict[str, Any]:
    try:
        return service.start_recording()
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.post("/api/record/stop")
def record_stop() -> dict[str, Any]:
    return service.stop_recording()


@app.get("/api/preview/{cam_name}.jpg")
def preview_jpeg(cam_name: str) -> Response:
    data = service.get_preview_jpeg(cam_name)
    if not data:
        # 1x1 占位
        raise HTTPException(status_code=404, detail="no preview")
    return Response(content=data, media_type="image/jpeg")


@app.get("/api/recordings")
def list_recordings() -> list[dict[str, Any]]:
    root = recordings_dir()
    items: list[dict[str, Any]] = []
    for d in sorted(root.iterdir(), reverse=True):
        if not d.is_dir():
            continue
        meta_path = d / "meta.json"
        meta: dict[str, Any] = {}
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
        files = sorted(
            [
                f.name
                for f in d.iterdir()
                if f.suffix.lower() in {".avi", ".mp4", ".mkv"} and f.is_file()
            ]
        )
        items.append(
            {
                "session": d.name,
                "files": files,
                "meta": meta,
            }
        )
    return items


@app.get("/api/recordings/{session}/{filename}")
def get_recording_file(session: str, filename: str) -> FileResponse:
    path = recordings_dir() / session / filename
    if not path.exists() or not path.is_file():
        raise HTTPException(status_code=404, detail="file not found")
    # 简单防穿越
    if ".." in session or ".." in filename or "/" in session or "\\" in session:
        raise HTTPException(status_code=400, detail="invalid path")
    media = "video/x-msvideo" if path.suffix.lower() == ".avi" else "video/mp4"
    return FileResponse(path, media_type=media, filename=filename)


@app.websocket("/ws/preview")
async def ws_preview(ws: WebSocket) -> None:
    await ws.accept()
    import asyncio

    try:
        while True:
            names = service.list_preview_names() or ["cam0", "cam1"]
            payload: dict[str, Any] = {"type": "preview", "frames": {}}
            for name in names:
                jpg = service.get_preview_jpeg(name)
                if jpg:
                    import base64

                    payload["frames"][name] = base64.b64encode(jpg).decode("ascii")
            payload["status"] = {
                "recording": service.status.recording,
                "sync_enabled": service.status.sync_enabled,
                "running": service.status.running,
            }
            await ws.send_json(payload)
            await asyncio.sleep(1 / 15)
    except WebSocketDisconnect:
        return
    except Exception:
        try:
            await ws.close()
        except Exception:
            pass


@app.get("/")
def index() -> FileResponse:
    return FileResponse(FRONTEND / "index.html")


app.mount("/static", StaticFiles(directory=str(FRONTEND)), name="static")


def run() -> None:
    import uvicorn

    cfg = load_config()
    host = cfg.get("server", {}).get("host", "0.0.0.0")
    port = int(cfg.get("server", {}).get("port", 8080))
    uvicorn.run("backend.main:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    run()
