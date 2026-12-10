"""Document library API: upload, list, delete financial documents for RAG."""
from fastapi.concurrency import run_in_threadpool
from fastapi import APIRouter, UploadFile, File, Depends, Form, HTTPException
from sqlalchemy.orm import Session
from typing import Optional

from app.core.auth import get_current_user
from app.core import llm
from app.db.session import get_db
from app.db import models

router = APIRouter(prefix="/api/documents", tags=["documents"])

MAX_BYTES = 50 * 1024 * 1024  # 50 MB

SOURCE_TYPES = {"board_paper", "audit", "invoice", "contract", "chart_of_accounts", "policy", "other"}
FILE_TYPES = {"pdf", "docx", "xlsx", "xls", "csv", "txt", "md"}


async def _read_capped(file: UploadFile) -> bytes:
    chunks, total = [], 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_BYTES:
            raise HTTPException(413, detail="File too large — max 50 MB.")
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("")
async def upload_document(
    file: UploadFile = File(...),
    source_type: Optional[str] = Form("other"),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    """Ingest a financial document into the org's knowledge library."""
    from app.engine import rag as R

    ext = (file.filename or "").rsplit(".", 1)[-1].lower()
    if ext not in FILE_TYPES:
        raise HTTPException(400, detail=f"Unsupported file type .{ext}. Supported: {', '.join(sorted(FILE_TYPES))}.")
    if source_type not in SOURCE_TYPES:
        source_type = "other"

    file_bytes = await _read_capped(file)
    name = file.filename or f"document.{ext}"

    if llm.client is None:
        raise HTTPException(503, detail="AI service is not configured — cannot generate embeddings.")

    try:
        # ingest_document makes blocking network calls (embeddings). Run it in
        # the thread pool: called directly in this async handler it froze the
        # whole server, every user's requests included, until it returned.
        doc_id = await run_in_threadpool(
            R.ingest_document,
            db=db,
            org_id=user.org_id,
            file_bytes=file_bytes,
            name=name,
            file_type=ext,
            source_type=source_type,
            user_id=user.id,
            client=llm.client,
        )
    except R.RagError as e:
        raise HTTPException(422, detail=str(e))

    doc = db.query(models.Document).filter(models.Document.id == doc_id).first()
    return {
        "id": doc.id,
        "name": doc.name,
        "file_type": doc.file_type,
        "source_type": doc.source_type,
        "chunk_count": doc.chunk_count,
        "created_at": doc.created_at.isoformat() if doc.created_at else None,
    }


@router.get("")
def list_documents(
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    """List all documents in the org's library."""
    docs = (
        db.query(models.Document)
        .filter(models.Document.org_id == user.org_id)
        .order_by(models.Document.created_at.desc())
        .all()
    )
    return [
        {
            "id": d.id,
            "name": d.name,
            "file_type": d.file_type,
            "source_type": d.source_type,
            "chunk_count": d.chunk_count,
            "created_at": d.created_at.isoformat() if d.created_at else None,
        }
        for d in docs
    ]


@router.delete("/{doc_id}")
def delete_document(
    doc_id: int,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    """Delete a document and all its chunks."""
    doc = (
        db.query(models.Document)
        .filter(models.Document.id == doc_id, models.Document.org_id == user.org_id)
        .first()
    )
    if not doc:
        raise HTTPException(404, detail="Document not found.")
    db.delete(doc)
    db.commit()
    return {"deleted": doc_id}
