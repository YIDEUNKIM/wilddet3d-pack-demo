"""FastAPI server.

Endpoints:
    GET  /                      → index.html (static/)
    GET  /static/*              → static assets (JS, CSS, bundled packer)
    POST /api/process           → multipart upload (image) → pipeline JSON
    GET  /api/history           → list of past jobs
    GET  /api/history/{job_id}  → full pipeline JSON for that job
    DELETE /api/history/{job_id}
    GET  /api/image/{job_id}    → uploaded image
    GET  /api/health
"""

from __future__ import annotations

import dataclasses
import datetime
import json
import os
import shutil
import tempfile
import threading
import traceback
import uuid

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from pipeline import get_detector, process_image

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(THIS_DIR, "static")
HISTORY_DIR = os.path.join(THIS_DIR, "history")
os.makedirs(HISTORY_DIR, exist_ok=True)


_JOBS: dict[str, str] = {}
_JOBS_LOCK = threading.Lock()


def _reload_history() -> None:
    with _JOBS_LOCK:
        _JOBS.clear()
        for d in sorted(os.listdir(HISTORY_DIR)):
            p = os.path.join(HISTORY_DIR, d)
            if os.path.isdir(p) and os.path.isfile(os.path.join(p, "meta.json")):
                _JOBS[d] = p
    print(f"==> Loaded {len(_JOBS)} jobs from history")


_reload_history()

app = FastAPI(title="wilddet3d-pack-demo")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve Vite build assets at their root paths.
_ASSETS_DIR = os.path.join(STATIC_DIR, "assets")
if os.path.isdir(_ASSETS_DIR):
    app.mount("/assets", StaticFiles(directory=_ASSETS_DIR), name="assets")


@app.on_event("startup")
def _preload_detector() -> None:
    print("==> Preloading detector...")
    det = get_detector()
    if hasattr(det, "_ensure_loaded"):
        det._ensure_loaded()
    print(f"==> Detector ready: {det.name}")


@app.get("/")
def root() -> FileResponse:
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


@app.get("/favicon.svg")
def favicon() -> FileResponse:
    return FileResponse(os.path.join(STATIC_DIR, "favicon.svg"))


@app.get("/icons.svg")
def icons() -> FileResponse:
    return FileResponse(os.path.join(STATIC_DIR, "icons.svg"))


@app.post("/api/process")
async def api_process(image: UploadFile = File(...)) -> JSONResponse:
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    job_id = f"{ts}_{uuid.uuid4().hex[:6]}"
    work_dir = tempfile.mkdtemp(prefix=f"wd3dweb_{job_id}_")
    orig_name = image.filename or "upload.jpg"
    ext = os.path.splitext(orig_name)[1].lower() or ".jpg"
    upload_path = os.path.join(work_dir, f"upload{ext}")
    with open(upload_path, "wb") as f:
        f.write(await image.read())

    try:
        result = process_image(upload_path, work_root=work_dir)
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"pipeline error: {e}") from e

    history_dir = os.path.join(HISTORY_DIR, job_id)
    os.makedirs(history_dir, exist_ok=True)
    shutil.copy2(
        os.path.join(work_dir, "served", "input.jpg"),
        os.path.join(history_dir, "input.jpg"),
    )

    result_dict = dataclasses.asdict(result)
    result_dict["job_id"] = job_id
    result_dict["original_filename"] = orig_name
    result_dict["timestamp"] = datetime.datetime.now().isoformat(timespec="seconds")
    result_dict["image_url"] = f"/api/image/{job_id}"
    with open(os.path.join(history_dir, "meta.json"), "w") as f:
        json.dump(result_dict, f)

    with _JOBS_LOCK:
        _JOBS[job_id] = history_dir

    shutil.rmtree(work_dir, ignore_errors=True)
    return JSONResponse(result_dict)


@app.get("/api/history")
def list_history() -> list[dict]:
    items: list[dict] = []
    with _JOBS_LOCK:
        jobs_snapshot = list(_JOBS.items())
    for job_id, path in jobs_snapshot:
        meta_path = os.path.join(path, "meta.json")
        try:
            with open(meta_path) as f:
                m = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        items.append(
            {
                "job_id": job_id,
                "timestamp": m.get("timestamp"),
                "filename": m.get("original_filename", ""),
                "bb2d_count": len(m.get("bb2d", [])),
                "bb3d_count": len(m.get("bb3d_all", [])),
                "pack_count": len(m.get("pack_items", [])),
                "image_url": f"/api/image/{job_id}",
                "detector": m.get("detector", ""),
            }
        )
    items.sort(key=lambda x: x.get("timestamp") or "", reverse=True)
    return items


@app.get("/api/history/{job_id}")
def get_history(job_id: str) -> dict:
    with _JOBS_LOCK:
        path = _JOBS.get(job_id)
    if not path:
        raise HTTPException(status_code=404, detail="unknown job")
    meta_path = os.path.join(path, "meta.json")
    if not os.path.isfile(meta_path):
        raise HTTPException(status_code=404, detail="meta not found")
    with open(meta_path) as f:
        return json.load(f)


@app.delete("/api/history/{job_id}")
def delete_history(job_id: str) -> dict:
    with _JOBS_LOCK:
        path = _JOBS.pop(job_id, None)
    if not path:
        raise HTTPException(status_code=404, detail="unknown job")
    shutil.rmtree(path, ignore_errors=True)
    return {"ok": True, "job_id": job_id}


@app.get("/api/image/{job_id}")
def api_image(job_id: str) -> FileResponse:
    with _JOBS_LOCK:
        path = _JOBS.get(job_id)
    if not path:
        raise HTTPException(status_code=404, detail="unknown job")
    img_path = os.path.join(path, "input.jpg")
    if not os.path.isfile(img_path):
        raise HTTPException(status_code=404, detail="image not found")
    return FileResponse(img_path, media_type="image/jpeg")


@app.get("/api/health")
def health() -> dict:
    return {
        "ok": True,
        "jobs": len(_JOBS),
        "detector": os.environ.get("BOXERWEB_DETECTOR", "stub"),
    }


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("BOXERWEB_PORT", "8765"))
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")
