"""
FastAPI Router for Doclear Financial Extractor
----------------------------------------------
Completely isolated from Traxcn Text Removal endpoints.
Mounted under /api/financial/*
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
from fastapi import APIRouter, BackgroundTasks, File, HTTPException, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from financial_exporter import export_to_excel, export_to_pdf
from financial_extractor import FinancialExtractor

router = APIRouter(prefix="/api/financial", tags=["Financial Extractor"])

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FIN_STORAGE_DIR = os.path.join(os.environ.get("STORAGE_DIR", os.path.join(BASE_DIR, "storage")), "financial")
FIN_UPLOAD_DIR = os.path.join(FIN_STORAGE_DIR, "uploads")
FIN_RESULTS_DIR = os.path.join(FIN_STORAGE_DIR, "results")

os.makedirs(FIN_UPLOAD_DIR, exist_ok=True)
os.makedirs(FIN_RESULTS_DIR, exist_ok=True)

extractor = FinancialExtractor()

# Isolated in-memory registry for financial extraction jobs
financial_files_db: Dict[str, Dict[str, Any]] = {}
financial_cancel_events: Dict[str, threading.Event] = {}


def _format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.2f} MB"


def _persist_result(file_id: str, result: Dict[str, Any]) -> None:
    try:
        out_path = os.path.join(FIN_RESULTS_DIR, f"{file_id}.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[FinancialRoutes] Failed to persist result {file_id}: {e}")


def _load_result(file_id: str) -> Optional[Dict[str, Any]]:
    rec = financial_files_db.get(file_id)
    if rec and rec.get("result"):
        return rec["result"]
    out_path = os.path.join(FIN_RESULTS_DIR, f"{file_id}.json")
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
        "has_result": bool(res and res.get("rows")),
        "company_name": (res.get("metadata") or {}).get("company_name"),
        "financial_year": (res.get("metadata") or {}).get("financial_year"),
        "row_count": (res.get("summary") or {}).get("total_rows", 0),
        "column_count": (res.get("summary") or {}).get("column_count", 0),
        "detected_pages": res.get("detected_pages", []),
    }


def _run_extraction_job(file_id: str) -> None:
    rec = financial_files_db.get(file_id)
    if not rec:
        return
    cancel_ev = financial_cancel_events.setdefault(file_id, threading.Event())
    cancel_ev.clear()

    rec["status"] = "PROCESSING"
    rec["status_label"] = "Extracting..."
    rec["progress"] = 3
    rec["stage_message"] = "Starting extraction engine..."
    rec["error_message"] = None

    def _cb(pct: int, msg: str):
        rec["progress"] = pct
        rec["stage_message"] = msg

    try:
        result = extractor.extract_pdf(
            pdf_path=rec["upload_path"],
            source_filename=rec["filename"],
            progress_callback=_cb,
            cancel_event=cancel_ev,
        )
        rec["result"] = result
        rec["status"] = result["status"]
        rec["status_label"] = result["status_label"]
        rec["progress"] = 100
        rec["error_message"] = result.get("error_message")
        rec["stage_message"] = result.get("error_message") or f"Extracted {result['summary']['total_rows']} rows"
        _persist_result(file_id, result)
    except Exception as e:
        rec["status"] = "FAILED"
        rec["status_label"] = "Extraction Failed"
        rec["progress"] = 0
        rec["error_message"] = str(e)
        rec["stage_message"] = f"Error: {e}"


class UpdateResultPayload(BaseModel):
    metadata: Optional[Dict[str, str]] = None
    rows: Optional[List[Dict[str, Any]]] = None
    columns: Optional[List[Dict[str, str]]] = None


@router.post("/upload")
async def upload_financial_pdfs(files: List[UploadFile] = File(...)):
    """Uploads one or multiple large MCA PDF files for financial extraction."""
    if not files:
        raise HTTPException(status_code=400, detail="No files provided.")

    uploaded: List[Dict[str, Any]] = []
    for upload in files:
        if not upload.filename or not upload.filename.lower().endswith(".pdf"):
            raise HTTPException(status_code=400, detail=f"Only PDF files are supported (got {upload.filename}).")

        file_id = str(uuid.uuid4())
        safe_name = os.path.basename(upload.filename)
        dest_path = os.path.join(FIN_UPLOAD_DIR, f"{file_id}_{safe_name}")

        total_bytes = 0
        try:
            with open(dest_path, "wb") as out:
                while True:
                    chunk = await upload.read(1024 * 1024)  # 1MB streaming chunks for large PDFs
                    if not chunk:
                        break
                    out.write(chunk)
                    total_bytes += len(chunk)
        except Exception as e:
            if os.path.exists(dest_path):
                os.remove(dest_path)
            raise HTTPException(status_code=500, detail=f"Failed to store {safe_name}: {e}")

        # Validate PDF & count pages quickly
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
            "stage_message": "Uploaded & ready for extraction",
            "error_message": None,
            "uploaded_at": time.time(),
            "result": None,
        }
        financial_files_db[file_id] = rec
        uploaded.append(_file_summary(rec))

    return {"uploaded": uploaded, "files": [_file_summary(r) for r in financial_files_db.values()]}


@router.get("/files")
def list_financial_files():
    items = sorted(financial_files_db.values(), key=lambda r: r.get("uploaded_at", 0), reverse=True)
    return {"files": [_file_summary(r) for r in items]}


@router.delete("/files/{file_id}")
def delete_financial_file(file_id: str):
    rec = financial_files_db.pop(file_id, None)
    if not rec:
        raise HTTPException(status_code=404, detail="File not found.")
    ev = financial_cancel_events.pop(file_id, None)
    if ev:
        ev.set()
    for p in (rec.get("upload_path"), os.path.join(FIN_RESULTS_DIR, f"{file_id}.json")):
        if p and os.path.exists(p):
            try:
                os.remove(p)
            except Exception:
                pass
    return {"message": "File removed.", "id": file_id}


@router.delete("/clear")
def clear_financial_files():
    for ev in financial_cancel_events.values():
        ev.set()
    financial_cancel_events.clear()
    financial_files_db.clear()
    for directory in (FIN_UPLOAD_DIR, FIN_RESULTS_DIR):
        if os.path.exists(directory):
            for fname in os.listdir(directory):
                p = os.path.join(directory, fname)
                if os.path.isfile(p):
                    try:
                        os.remove(p)
                    except Exception:
                        pass
    return {"message": "All financial extractor files cleared."}


@router.post("/extract/{file_id}")
def extract_single(file_id: str, background_tasks: BackgroundTasks):
    rec = financial_files_db.get(file_id)
    if not rec:
        raise HTTPException(status_code=404, detail="File not found.")
    if rec["status"] == "PROCESSING":
        return {"message": "Already extracting", "file": _file_summary(rec)}
    rec["status"] = "PROCESSING"
    rec["status_label"] = "Extracting..."
    rec["progress"] = 5
    rec["stage_message"] = "Queued for extraction..."
    background_tasks.add_task(_run_extraction_job, file_id)
    return {"message": "Extraction started", "file": _file_summary(rec)}


@router.post("/extract-all")
def extract_all(background_tasks: BackgroundTasks):
    started = []
    for fid, rec in financial_files_db.items():
        if rec["status"] in ("READY", "FAILED", "PARTIAL", "NEEDS_REVIEW"):
            rec["status"] = "PROCESSING"
            rec["status_label"] = "Extracting..."
            rec["progress"] = 5
            rec["stage_message"] = "Queued for extraction..."
            background_tasks.add_task(_run_extraction_job, fid)
            started.append(fid)
    return {"message": f"Started extraction for {len(started)} file(s).", "started": started}


@router.get("/result/{file_id}")
def get_extraction_result(file_id: str):
    if file_id not in financial_files_db:
        raise HTTPException(status_code=404, detail="File not found.")
    result = _load_result(file_id)
    if not result:
        return {"file": _file_summary(financial_files_db[file_id]), "result": None}
    return {"file": _file_summary(financial_files_db[file_id]), "result": result}


@router.put("/result/{file_id}")
def update_extraction_result(file_id: str, payload: UpdateResultPayload):
    """Persists manual user edits so Excel and PDF exports include all edits."""
    rec = financial_files_db.get(file_id)
    if not rec:
        raise HTTPException(status_code=404, detail="File not found.")
    result = _load_result(file_id)
    if not result:
        raise HTTPException(status_code=400, detail="No extraction result available to edit.")

    if payload.metadata is not None:
        result["metadata"] = payload.metadata
    if payload.columns is not None:
        result["columns"] = payload.columns
    if payload.rows is not None:
        result["rows"] = payload.rows
        result["summary"]["total_rows"] = len(payload.rows)
        result["summary"]["review_rows"] = sum(1 for r in payload.rows if r.get("needs_review"))

    rec["result"] = result
    _persist_result(file_id, result)
    return {"message": "Changes saved.", "result": result}


@router.get("/export/{file_id}/excel")
def download_excel(file_id: str):
    result = _load_result(file_id)
    if not result or not result.get("rows"):
        raise HTTPException(status_code=404, detail="No extracted financial data available for export.")

    xlsx_bytes, filename = export_to_excel(result)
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


@router.get("/export/{file_id}/pdf")
def download_pdf(file_id: str):
    result = _load_result(file_id)
    if not result or not result.get("rows"):
        raise HTTPException(status_code=404, detail="No extracted financial data available for export.")

    pdf_bytes, filename = export_to_pdf(result)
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
def preview_source_page(file_id: str, page_num: int):
    rec = financial_files_db.get(file_id)
    if not rec or not os.path.exists(rec.get("upload_path", "")):
        raise HTTPException(status_code=404, detail="Source PDF not found.")
    img_bytes = extractor.render_page_preview(rec["upload_path"], page_num, dpi=135)
    return Response(content=img_bytes, media_type="image/png")
