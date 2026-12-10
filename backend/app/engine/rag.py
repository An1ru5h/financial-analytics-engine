"""Harvey-like RAG for financial documents.

Flow:
  ingest_document() -> parse -> embed -> write DocumentChunk rows
  retrieve()        -> embed question -> cosine similarity -> top-k chunks
  answer()          -> build context prompt -> LLM generates cited answer

Supported file types: PDF, DOCX, XLSX, CSV, TXT.
Embeddings: OpenAI text-embedding-3-small (1536 dims), stored as JSON in SQLite.
"""
from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional

logger = logging.getLogger("sidwell.rag")

EMBED_MODEL = "text-embedding-3-small"
CHUNK_SIZE = 600        # characters per chunk (roughly 150 tokens)
CHUNK_OVERLAP = 100     # overlap so sentences aren't cut
TOP_K = 5


class RagError(ValueError):
    pass


@dataclass
class Chunk:
    text: str
    page_or_section: str = ""


# ---------------------------------------------------------------------------
# Parsing: extract text chunks from a file
# ---------------------------------------------------------------------------

def _chunk_text(text: str, source: str = "") -> List[Chunk]:
    """Split long text into overlapping chunks."""
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    chunks, start = [], 0
    while start < len(text):
        end = min(start + CHUNK_SIZE, len(text))
        # Prefer a paragraph or sentence break near the end
        for sep in ("\n\n", "\n", ". ", " "):
            cut = text.rfind(sep, start + CHUNK_SIZE // 2, end)
            if cut != -1:
                end = cut + len(sep)
                break
        chunks.append(Chunk(text=text[start:end].strip(), page_or_section=source))
        if end >= len(text):
            # Without this the overlap step put `start` back before the end of
            # the text on every pass: the loop never finished, for any document,
            # and the request froze the server while it ate memory.
            break
        start = max(end - CHUNK_OVERLAP, start + 1)
    return [c for c in chunks if len(c.text) > 30]


def parse_pdf(file_bytes: bytes) -> List[Chunk]:
    try:
        from pdfminer.high_level import extract_pages
        from pdfminer.layout import LTTextContainer
        import io
        chunks = []
        for page_num, page in enumerate(extract_pages(io.BytesIO(file_bytes)), 1):
            page_text = "".join(
                elem.get_text() for elem in page if isinstance(elem, LTTextContainer)
            )
            chunks.extend(_chunk_text(page_text, f"p. {page_num}"))
        return chunks
    except ImportError:
        raise RagError("PDF parsing requires pdfminer.six (pip install pdfminer.six).")
    except Exception as e:
        raise RagError(f"Could not read PDF: {e}")


def parse_docx(file_bytes: bytes) -> List[Chunk]:
    try:
        import docx
        import io
        doc = docx.Document(io.BytesIO(file_bytes))
        heading, parts = "", []
        for para in doc.paragraphs:
            if para.style.name.startswith("Heading"):
                if parts:
                    for c in _chunk_text("\n".join(parts), heading):
                        yield c
                heading, parts = para.text.strip(), []
            elif para.text.strip():
                parts.append(para.text.strip())
        if parts:
            yield from _chunk_text("\n".join(parts), heading)
    except ImportError:
        raise RagError("DOCX parsing requires python-docx (pip install python-docx).")
    except Exception as e:
        raise RagError(f"Could not read DOCX: {e}")


def parse_docx(file_bytes: bytes) -> List[Chunk]:
    try:
        import docx
        import io
        doc = docx.Document(io.BytesIO(file_bytes))
        sections: list[tuple[str, list[str]]] = []
        heading, parts = "", []
        for para in doc.paragraphs:
            if para.style.name.startswith("Heading"):
                if parts:
                    sections.append((heading, parts))
                heading, parts = para.text.strip(), []
            elif para.text.strip():
                parts.append(para.text.strip())
        if parts:
            sections.append((heading, parts))
        chunks = []
        for h, ps in sections:
            chunks.extend(_chunk_text("\n".join(ps), h))
        return chunks
    except ImportError:
        raise RagError("DOCX parsing requires python-docx (pip install python-docx).")
    except Exception as e:
        raise RagError(f"Could not read DOCX: {e}")


def parse_xlsx(file_bytes: bytes) -> List[Chunk]:
    try:
        import openpyxl, io
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        chunks = []
        for sheet in wb.worksheets:
            rows = []
            for row in sheet.iter_rows(values_only=True):
                if any(v is not None for v in row):
                    rows.append("\t".join("" if v is None else str(v) for v in row))
            if rows:
                chunks.extend(_chunk_text("\n".join(rows), sheet.title))
        return chunks
    except ImportError:
        raise RagError("XLSX parsing requires openpyxl (pip install openpyxl).")
    except Exception as e:
        raise RagError(f"Could not read XLSX: {e}")


def parse_text(file_bytes: bytes) -> List[Chunk]:
    try:
        text = file_bytes.decode("utf-8", errors="replace")
        return _chunk_text(text)
    except Exception as e:
        raise RagError(f"Could not read file: {e}")


def parse_document(file_bytes: bytes, file_type: str) -> List[Chunk]:
    t = file_type.lower().lstrip(".")
    if t == "pdf":
        return parse_pdf(file_bytes)
    if t == "docx":
        return parse_docx(file_bytes)
    if t in ("xlsx", "xls"):
        return parse_xlsx(file_bytes)
    return parse_text(file_bytes)  # csv, txt, md, etc.


# ---------------------------------------------------------------------------
# Embedding
# ---------------------------------------------------------------------------

def embed_texts(texts: List[str], client) -> List[List[float]]:
    """Embed a batch of texts using OpenAI text-embedding-3-small."""
    if not texts:
        return []
    # batch in groups of 100 (OpenAI limit per request is 2048 inputs, but
    # keeping small to stay within token limits for long financial documents)
    result = []
    for i in range(0, len(texts), 100):
        batch = texts[i:i + 100]
        resp = client.embeddings.create(model=EMBED_MODEL, input=batch)
        result.extend(item.embedding for item in resp.data)
    return result


# ---------------------------------------------------------------------------
# Ingest
# ---------------------------------------------------------------------------

def ingest_document(db, org_id: int, file_bytes: bytes, name: str,
                    file_type: str, source_type: str, user_id: Optional[int],
                    client) -> int:
    """Parse → embed → persist. Returns the new Document.id."""
    from app.db import models

    chunks = parse_document(file_bytes, file_type)
    if not chunks:
        raise RagError("No text could be extracted from the file.")

    # Not every provider serves an embeddings model (Groq doesn't). Keep the
    # document anyway: its chunks are stored without vectors and found by
    # keyword search instead (see retrieve), rather than refusing the upload.
    try:
        embeddings = embed_texts([c.text for c in chunks], client)
    except Exception as e:  # provider has no embeddings, or the call failed
        logger.warning("embeddings unavailable, storing %s for keyword search: %s", name, str(e)[:200])
        embeddings = [None] * len(chunks)

    doc = models.Document(
        org_id=org_id,
        name=name,
        file_type=file_type,
        source_type=source_type,
        chunk_count=len(chunks),
        upload_by_user_id=user_id,
        created_at=datetime.utcnow(),
    )
    db.add(doc)
    db.flush()  # get doc.id

    for idx, (chunk, emb) in enumerate(zip(chunks, embeddings)):
        db.add(models.DocumentChunk(
            document_id=doc.id,
            org_id=org_id,
            chunk_index=idx,
            text=chunk.text,
            page_or_section=chunk.page_or_section,
            embedding_json=json.dumps(emb) if emb is not None else None,
        ))

    db.commit()
    return doc.id


# ---------------------------------------------------------------------------
# Retrieval
# ---------------------------------------------------------------------------

def _cosine(a: List[float], b: List[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    return dot / (na * nb) if na and nb else 0.0


@dataclass
class RetrievedChunk:
    chunk_id: int
    document_id: int
    document_name: str
    source_type: str
    page_or_section: str
    text: str
    score: float


_STOP = set("""a an and are as at be by for from has have how in is it its of on or our that the
this to was were what when where which who why with did does do about any all""".split())


def _terms(text: str) -> List[str]:
    return [t for t in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(t) > 2 and t not in _STOP]


def _keyword_scores(question: str, texts: List[str]) -> List[float]:
    """Score each text by the question terms it contains, weighted by rarity.

    0..1: 1 means every question term is present. Used when the provider has
    no embeddings model, so document search still works on any provider.
    """
    q = set(_terms(question))
    if not q or not texts:
        return [0.0] * len(texts)
    docs = [set(_terms(t)) for t in texts]
    n = len(docs)
    idf = {t: math.log(1 + n / (1 + sum(1 for d in docs if t in d))) for t in q}
    total = sum(idf.values()) or 1.0
    return [sum(idf[t] for t in q if t in d) / total for d in docs]


def retrieve(db, org_id: int, question: str, client, top_k: int = TOP_K) -> List[RetrievedChunk]:
    """Return the top-k document chunks most relevant to the question.

    Semantic (cosine) when the chunks and the question can be embedded; keyword
    otherwise. Keyword matches with no question term in them are dropped, so an
    unrelated question finds nothing rather than the five least-bad chunks.
    """
    from app.db import models

    chunks = (
        db.query(models.DocumentChunk, models.Document.name, models.Document.source_type)
        .join(models.Document, models.DocumentChunk.document_id == models.Document.id)
        .filter(models.DocumentChunk.org_id == org_id)
        .all()
    )
    if not chunks:
        return []

    q_emb = None
    if any(c.embedding_json for c, _, _ in chunks):
        try:
            q_emb = embed_texts([question], client)[0]
        except Exception as e:
            logger.warning("question embedding failed, using keyword search: %s", str(e)[:200])

    kw = _keyword_scores(question, [c.text for c, _, _ in chunks])
    scored = []
    for (chunk, doc_name, src_type), k in zip(chunks, kw):
        if q_emb is not None and chunk.embedding_json:
            score = _cosine(q_emb, json.loads(chunk.embedding_json))
        elif k > 0:
            score = k
        else:
            continue
        scored.append(RetrievedChunk(
            chunk_id=chunk.id,
            document_id=chunk.document_id,
            document_name=doc_name,
            source_type=src_type,
            page_or_section=chunk.page_or_section or "",
            text=chunk.text,
            score=score,
        ))

    scored.sort(key=lambda c: c.score, reverse=True)
    return scored[:top_k]


# ---------------------------------------------------------------------------
# Answer generation
# ---------------------------------------------------------------------------

ANSWER_SYSTEM = """You are a financial analyst assistant. Answer the user's question using ONLY the document passages provided below.
For every fact or figure you state, cite its source as [Doc: <document name>, <page/section>].
If the passages don't contain enough information to answer the question, say so clearly — do not guess or use outside knowledge.
Be concise and precise. Financial figures should be reproduced exactly as they appear in the passages."""


def answer(question: str, chunks: List[RetrievedChunk], call) -> str:
    """Generate a cited answer from the retrieved chunks."""
    context_parts = []
    for i, c in enumerate(chunks, 1):
        source = f"{c.document_name}"
        if c.page_or_section:
            source += f", {c.page_or_section}"
        context_parts.append(f"[{i}] Source: {source}\n{c.text}")

    context = "\n\n---\n\n".join(context_parts)
    user_msg = f"Question: {question}\n\nPassages:\n\n{context}"
    return call(ANSWER_SYSTEM, user_msg)
