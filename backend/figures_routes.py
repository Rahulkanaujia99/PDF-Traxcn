"""
FastAPI Router for Doclear Figures Extractor
--------------------------------------------
Completely isolated from Financial Extractor (/api/financial/*) and
Traxcn Text Removal (/api/*). Mounted under /api/figures/*.
"""

import json
import os
import re
import threading
import time
import urllib.parse
import uuid
from typing import Any, Dict, List, Optional

import pymupdf
from fastapi import APIRouter, BackgroundTasks, File, HTTPException, Query, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from figures_exporter import export_figures_to_excel, export_figures_to_pdf
from figures_extractor import FiguresExtractor

router = APIRouter(prefix="/api/figures", tags=["Figures Extractor"])

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FIG_STORAGE_DIR = os.path.join(os.environ.get("STORAGE_DIR", os.path.join(BASE_DIR, "storage")), "figures")
FIG_UPLOAD_DIR = os.path.join(FIG_STORAGE_DIR, "uploads")
FIG_RESULTS_DIR = os.path.join(FIG_STORAGE_DIR, "results")

os.makedirs(FIG_UPLOAD_DIR, exist_ok=True)
os.makedirs(FIG_RESULTS_DIR, exist_ok=True)

extractor = FiguresExtractor()

figures_files_db: Dict[str, Dict[str, Any]] = {}
figures_cancel_events: Dict[str, threading.Event] = {}


def _format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.2f} MB"


def _persist_result(file_id: str, result: Dict[str, Any]) -> None:
    try:
        out_path = os.path.join(FIG_RESULTS_DIR, f"{file_id}.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[FiguresRoutes] Failed to persist result {file_id}: {e}")


def _load_result(file_id: str) -> Optional[Dict[str, Any]]:
    rec = figures_files_db.get(file_id)
    if rec and rec.get("result"):
        return rec["result"]
    out_path = os.path.join(FIG_RESULTS_DIR, f"{file_id}.json")
    if os.path.exists(out_path):
        try:
            with open(out_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if rec:
                rec["result"] = data
            return data
        except Exception:
            pass
    return None


def _file_summary(rec: Dict[str, Any]) -> Dict[str, Any]:
    res = rec.get("result") or {}
    return {
        "id": rec["id"],
        "filename": rec["filename"],
        "size_bytes": rec["size_bytes"],
        "size_formatted": rec["size_formatted"],
        "page_count": rec["page_count"],
        "status": rec["status"],
        "status_label": rec.get("status_label", rec["status"]),
        "progress": rec.get("progress", 0),
        "stage_message": rec.get("stage_message", ""),
        "error_message": rec.get("error_message"),
        "uploaded_at": rec.get("uploaded_at"),
        "has_result": bool(res and res.get("metrics")),
        "company_name": (res.get("metadata") or {}).get("company_name"),
        "financial_year": (res.get("metadata") or {}).get("financial_year"),
        "metrics_count": (res.get("summary") or {}).get("requested", 0),
        "found_count": ((res.get("summary") or {}).get("found_reported", 0) + (res.get("summary") or {}).get("calculated", 0)),
    }


def _run_figures_job(file_id: str, selected_metrics: List[str], custom_metrics: List[str]) -> None:
    rec = figures_files_db.get(file_id)
    if not rec:
        return
    ev = figures_cancel_events.setdefault(file_id, threading.Event())
    ev.clear()

    rec["status"] = "PROCESSING"
    rec["status_label"] = "Extracting..."
    rec["progress"] = 4
    rec["stage_message"] = "Starting selective figures extraction..."
    rec["error_message"] = None

    def _cb(pct: int, msg: str):
        rec["progress"] = pct
        rec["stage_message"] = msg

    try:
        result = extractor.extract_figures(
            pdf_path=rec["upload_path"],
            source_filename=rec["filename"],
            selected_metric_ids=selected_metrics,
            custom_metrics=custom_metrics,
            progress_callback=_cb,
            cancel_event=ev,
        )
        rec["result"] = result
        rec["status"] = result["status"]
        rec["status_label"] = result["status_label"]
        rec["progress"] = 100
        rec["error_message"] = result.get("error_message")
        found = result["summary"]["found_reported"] + result["summary"]["calculated"]
        rec["stage_message"] = result.get("error_message") or f"Found {found}/{result['summary']['requested']} selected figure(s)"
        _persist_result(file_id, result)
    except Exception as e:
        rec["status"] = "FAILED"
        rec["status_label"] = "Extraction Failed"
        rec["progress"] = 0
        rec["error_message"] = str(e)
        rec["stage_message"] = f"Error: {e}"


class ExtractFiguresRequest(BaseModel):
    file_ids: Optional[List[str]] = None
    selected_metrics: List[str]
    custom_metrics: List[str] = []


class UpdateFiguresPayload(BaseModel):
    metrics: List[Dict[str, Any]]


@router.get("/catalog")
def get_metric_catalog():
    """Returns all built-in selectable financial figures grouped by category."""
    return {"metrics": extractor.get_metric_catalog()}


@router.post("/upload")
async def upload_figures_pdfs(files: List[UploadFile] = File(...)):
    if not files:
        raise HTTPException(status_code=400, detail="No files provided.")

    uploaded: List[Dict[str, Any]] = []
    for upload in files:
        if not upload.filename or not upload.filename.lower().endswith(".pdf"):
            raise HTTPException(status_code=400, detail=f"Only PDF files are supported (got {upload.filename}).")

        file_id = str(uuid.uuid4())
        safe_name = os.path.basename(upload.filename)
        dest_path = os.path.join(FIG_UPLOAD_DIR, f"{file_id}_{safe_name}")

        total_bytes = 0
        try:
            with open(dest_path, "wb") as out:
                while True:
                    chunk = await upload.read(1024 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    total_bytes += len(chunk)
        except Exception as e:
            if os.path.exists(dest_path):
                os.remove(dest_path)
            raise HTTPException(status_code=500, detail=f"Failed to store {safe_name}: {e}")

        try:
            d = pymupdf.open(dest_path)
            page_count = len(d)
            d.close()
        except Exception as e:
            if os.path.exists(dest_path):
                os.remove(dest_path)
            raise HTTPException(status_code=400, detail=f"Invalid or corrupted PDF '{safe_name}': {e}")

        rec = {
            "id": file_id,
            "filename": safe_name,
            "upload_path": dest_path,
            "size_bytes": total_bytes,
            "size_formatted": _format_size(total_bytes),
            "page_count": page_count,
            "status": "READY",
            "status_label": "Ready to Extract",
            "progress": 0,
            "stage_message": "Uploaded & ready — select metrics to extract",
            "error_message": None,
            "uploaded_at": time.time(),
            "result": None,
        }
        figures_files_db[file_id] = rec
        uploaded.append(_file_summary(rec))

    return {"uploaded": uploaded, "files": [_file_summary(r) for r in figures_files_db.values()]}


@router.get("/files")
def list_figures_files():
    items = sorted(figures_files_db.values(), key=lambda r: r.get("uploaded_at", 0), reverse=True)
    return {"files": [_file_summary(r) for r in items]}


@router.delete("/files/{file_id}")
def delete_figures_file(file_id: str):
    rec = figures_files_db.pop(file_id, None)
    if not rec:
        raise HTTPException(status_code=404, detail="File not found.")
    ev = figures_cancel_events.pop(file_id, None)
    if ev:
        ev.set()
    for p in (rec.get("upload_path"), os.path.join(FIG_RESULTS_DIR, f"{file_id}.json")):
        if p and os.path.exists(p):
            try:
                os.remove(p)
            except Exception:
                pass
    return {"message": "File removed.", "id": file_id}


@router.delete("/clear")
def clear_figures_files():
    for ev in figures_cancel_events.values():
        ev.set()
    figures_cancel_events.clear()
    figures_files_db.clear()
    for directory in (FIG_UPLOAD_DIR, FIG_RESULTS_DIR):
        if os.path.exists(directory):
            for fname in os.listdir(directory):
                p = os.path.join(directory, fname)
                if os.path.isfile(p):
                    try:
                        os.remove(p)
                    except Exception:
                        pass
    return {"message": "All figures extractor files cleared."}


@router.post("/extract")
def extract_selected_figures(payload: ExtractFiguresRequest, background_tasks: BackgroundTasks):
    if not payload.selected_metrics and not payload.custom_metrics:
        raise HTTPException(status_code=400, detail="Please select at least one financial metric or add a custom metric.")

    targets = payload.file_ids if payload.file_ids else list(figures_files_db.keys())
    started = []
    for fid in targets:
        rec = figures_files_db.get(fid)
        if not rec:
            continue
        rec["status"] = "PROCESSING"
        rec["status_label"] = "Extracting..."
        rec["progress"] = 4
        rec["stage_message"] = "Queued for selective extraction..."
        background_tasks.add_task(_run_figures_job, fid, payload.selected_metrics, payload.custom_metrics)
        started.append(fid)

    if not started:
        raise HTTPException(status_code=404, detail="No uploaded PDF files found to extract.")

    return {"message": f"Started extracting figures from {len(started)} PDF(s).", "started": started}


@router.get("/results")
def get_all_figures_results():
    """Returns all completed results so the frontend can display a consolidated multi-company table."""
    items = sorted(figures_files_db.values(), key=lambda r: r.get("uploaded_at", 0))
    results: List[Dict[str, Any]] = []
    for rec in items:
        res = _load_result(rec["id"])
        if res and res.get("metrics"):
            results.append({"file_id": rec["id"], "filename": rec["filename"], **res})
    return {"results": results}


@router.get("/result/{file_id}")
def get_figures_result(file_id: str):
    if file_id not in figures_files_db:
        raise HTTPException(status_code=404, detail="File not found.")
    result = _load_result(file_id)
    if not result:
        return {"file": _file_summary(figures_files_db[file_id]), "result": None}
    return {"file": _file_summary(figures_files_db[file_id]), "result": result}


@router.put("/result/{file_id}")
def update_figures_result(file_id: str, payload: UpdateFiguresPayload):
    rec = figures_files_db.get(file_id)
    if not rec:
        raise HTTPException(status_code=404, detail="File not found.")
    result = _load_result(file_id)
    if not result:
        raise HTTPException(status_code=400, detail="No extraction result available to edit.")

    result["metrics"] = payload.metrics
    rec["result"] = result
    _persist_result(file_id, result)
    return {"message": "Changes saved.", "result": result}


@router.get("/export/excel")
def export_all_excel(file_ids: Optional[str] = Query(default=None)):
    target_ids = [x.strip() for x in file_ids.split(",") if x.strip()] if file_ids else list(figures_files_db.keys())
    results = []
    for fid in target_ids:
        res = _load_result(fid)
        if res and res.get("metrics"):
            results.append(res)
    if not results:
        raise HTTPException(status_code=404, detail="No extracted figures available to export.")

    title = results[0].get("source_filename", "Doclear_Figures") if len(results) == 1 else f"Consolidated_{len(results)}_Companies"
    xlsx_bytes, filename = export_figures_to_excel(results, export_title=title)
    ascii_name = re.sub(r"[^a-zA-Z0-9_\-\.]", "_", filename)
    encoded_name = urllib.parse.quote(filename)
    return StreamingResponse(
        iter([xlsx_bytes]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{encoded_name}',
            "Access-Control-Expose-Headers": "Content-Disposition, Content-Type",
        },
    )


@router.get("/export/pdf")
def export_all_pdf(file_ids: Optional[str] = Query(default=None)):
    target_ids = [x.strip() for x in file_ids.split(",") if x.strip()] if file_ids else list(figures_files_db.keys())
    results = []
    for fid in target_ids:
        res = _load_result(fid)
        if res and res.get("metrics"):
            results.append(res)
    if not results:
        raise HTTPException(status_code=404, detail="No extracted figures available to export.")

    title = results[0].get("source_filename", "Doclear_Figures") if len(results) == 1 else f"Consolidated_{len(results)}_Companies"
    pdf_bytes, filename = export_figures_to_pdf(results, export_title=title)
    ascii_name = re.sub(r"[^a-zA-Z0-9_\-\.]", "_", filename)
    encoded_name = urllib.parse.quote(filename)
    return StreamingResponse(
        iter([pdf_bytes]),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{encoded_name}',
            "Access-Control-Expose-Headers": "Content-Disposition, Content-Type",
        },
    )


@router.get("/preview/{file_id}/{page_num}")
def preview_highlighted_source(
    file_id: str,
    page_num: int,
    q: str = Query(default=""),
    value: str = Query(default=""),
):
    rec = figures_files_db.get(file_id)
    if not rec or not os.path.exists(rec.get("upload_path", "")):
        raise HTTPException(status_code=404, detail="Source PDF not found.")
    img_bytes = extractor.render_highlighted_preview(
        rec["upload_path"], page_num, highlight_query=q, value_hint=value, dpi=140
    )
    return Response(content=img_bytes, media_type="image/png")
