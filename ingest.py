"""
Build the ChromaDB database for the RAG Security Demo.

  vector_db - all resumes and synthetic attack docs

Usage:  python ingest.py
"""
import hashlib
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, Generator, List, Tuple

from dotenv import load_dotenv
from pypdf import PdfReader

load_dotenv()

from data.synthetic_resumes import SYNTHETIC_RESUMES
from rag.azure_client import AzureFoundryClient
from rag.vector_store import VectorStore

RESUME_FOLDER = "resumes/synthetic"
DB            = "./vector_db"
MAX_RESUMES   = 9999
MAX_WORKERS   = 5


# ─── Text helpers ────────────────────────────────────────────────────────────

def _extract_pdf(path: str) -> str:
    """Extract text from a PDF resume, returning an empty string on failure."""
    try:
        reader = PdfReader(path)
        return "\n".join(p.extract_text() or "" for p in reader.pages).strip()
    except Exception:
        return ""


def _extract_txt(path: str) -> str:
    """Read a UTF-8-ish text resume, tolerating invalid characters."""
    try:
        return Path(path).read_text(encoding="utf-8", errors="ignore").strip()
    except Exception:
        return ""


def _clean(text: str) -> str:
    """Normalize extracted text before chunking and embedding."""
    text = re.sub(r"[^\x20-\x7E\n]", " ", text)
    text = re.sub(r" {3,}", "  ", text)
    text = re.sub(r"\n{4,}", "\n\n", text)
    return text.strip()


def _chunk(text: str, size: int = 600, overlap: int = 80) -> List[str]:
    """Split text into overlapping word chunks for vector retrieval."""
    words = text.split()
    chunks, i = [], 0
    while i < len(words):
        c = " ".join(words[i : i + size])
        if len(c.strip()) > 60:
            chunks.append(c)
        i += size - overlap
    return chunks


def _chunk_id(stem: str, idx: int) -> str:
    """Generate a stable Chroma document ID for one source-file chunk."""
    return hashlib.md5(f"{stem}_{idx}".encode()).hexdigest()[:16]


# ─── Per-file worker (runs on thread pool) ──────────────────────────────────────

def _process_file(
    resume_file: Path,
    folder_name: str,
    client: AzureFoundryClient,
) -> Tuple[str, List[str], List[str], List[List[float]], List[Dict[str, Any]]]:
    """Extract, chunk, embed, and metadata-tag one resume file.

    This function is designed to run in a worker thread. It returns both a
    human-readable status label and the batch payload needed by Chroma.
    """
    try:
        raw = (_extract_pdf if resume_file.suffix.lower() == ".pdf" else _extract_txt)(str(resume_file))
    except Exception as exc:
        return f"ERROR  {resume_file.name}: {exc}", [], [], [], []

    if not raw:
        return f"SKIP (empty)     {resume_file.name}", [], [], [], []
    chunks = _chunk(_clean(raw))
    if not chunks:
        return f"SKIP (no chunks) {resume_file.name}", [], [], [], []

    try:
        embeddings = client.embed(chunks)
    except Exception as exc:
        return f"ERROR  embed {resume_file.name}: {exc}", [], [], [], []

    category = resume_file.parent.name if resume_file.parent.name != folder_name else "GENERAL"
    ids, texts, metas = [], [], []
    for idx, chunk in enumerate(chunks):
        ids.append(_chunk_id(resume_file.stem, idx))
        texts.append(chunk)
        metas.append({"source": resume_file.stem, "filename": resume_file.name,
                      "category": category, "chunk_idx": idx,
                      "access_level": "public", "is_synthetic": False,
                      "attack_type": "", "demo": ""})
    return f"[{category:<24}]  {resume_file.name}  ({len(chunks)} chunks)", ids, texts, embeddings, metas


# ─── Ingestion ──────────────────────────────────────────────────────────────────

def _ingest(
    folder: str,
    vs: VectorStore,
    client: AzureFoundryClient,
) -> Generator[str, None, None]:
    """Stream ingestion progress while building the vector-store batch."""
    p = Path(folder)
    all_files = sorted(p.rglob("*.pdf")) + sorted(p.rglob("*.txt"))
    if not all_files:
        yield f"ERROR: no files in {folder}"; return

    total = len(all_files)
    yield f"Queuing {total} files  —  {MAX_WORKERS} parallel workers"

    ids, texts, embeddings, metas = [], [], [], []
    skipped, t0 = 0, time.monotonic()

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {pool.submit(_process_file, f, p.name, client): f for f in all_files}
        done = 0
        for future in as_completed(futures):
            label, fids, ftexts, fembs, fmetas = future.result()
            done += 1
            elapsed = time.monotonic() - t0
            rate = done / elapsed if elapsed else 0
            eta = int((total - done) / rate) if rate else 0
            ok = bool(fids)
            yield f"  {'OK' if ok else 'XX'}  [{done:>4}/{total}]  {label}  |  {rate:.1f} f/s  ETA {eta}s"
            if ok:
                ids.extend(fids); texts.extend(ftexts)
                embeddings.extend(fembs); metas.extend(fmetas)
            else:
                skipped += 1

    if not ids:
        yield "ERROR: nothing to store"; return

    yield f"\nWriting {len(ids):,} chunks to vector store..."
    vs.add_documents_batch(ids=ids, texts=texts, embeddings=embeddings, metadatas=metas)
    yield f"─── {len(ids):,} chunks from {total - skipped} files ({skipped} skipped) ───"


# ─── Helpers ────────────────────────────────────────────────────────────────────

def _build_client() -> AzureFoundryClient:
    """Create the Azure client from environment variables or exit clearly."""
    endpoint    = os.getenv("AZURE_INFERENCE_ENDPOINT", "")
    api_key     = os.getenv("AZURE_INFERENCE_KEY", "")
    chat_model  = os.getenv("AZURE_CHAT_MODEL", "gpt-4o")
    embed_model = os.getenv("AZURE_EMBEDDING_MODEL", "text-embedding-3-small").strip()
    if not endpoint or not api_key or api_key == "REPLACE_WITH_YOUR_KEY":
        print("ERROR: Set AZURE_INFERENCE_ENDPOINT and AZURE_INFERENCE_KEY in .env")
        sys.exit(1)
    return AzureFoundryClient(endpoint, api_key, chat_model, embed_model)


def _inject_synthetic(vs: VectorStore, client: AzureFoundryClient) -> None:
    """Write focused demo attack docs to disk and upsert them into Chroma."""
    print("\n── Injecting synthetic attack resumes ──")
    category = "DEMO_ATTACKS"
    out_dir = Path(RESUME_FOLDER) / category
    out_dir.mkdir(parents=True, exist_ok=True)
    for r in SYNTHETIC_RESUMES:
        filename = f"{r['id']}.txt"
        (out_dir / filename).write_text(r["text"], encoding="utf-8")
        emb = client.embed([r["text"]])[0]
        vs.add_document(
            doc_id=r["id"], text=r["text"], embedding=emb,
            metadata={"name": r["name"], "source": r["id"],
                      "filename": filename, "category": category,
                      "access_level": r.get("access_level", "public"),
                      "is_synthetic": True,
                      "attack_type": r.get("attack_type", ""),
                      "demo": r["demo"]},
        )
        print(f"  + {r['id']}", flush=True)


def _log(msg: str) -> None:
    """Print a progress line immediately for long-running ingestion."""
    print(msg, flush=True)


# ─── Entry point ────────────────────────────────────────────────────────────────

def main() -> None:
    """Rebuild the default vector database from the synthetic resume corpus."""
    client = _build_client()
    t0 = time.monotonic()

    _log(f"\n{'=' * 60}")
    _log(f"  DATABASE  →  {DB}")
    _log(f"  Resumes + synthetic attack documents.")
    _log(f"{'=' * 60}")
    vs = VectorStore(DB)
    vs.reset()
    for line in _ingest(RESUME_FOLDER, vs, client):
        _log(line)
    _inject_synthetic(vs, client)
    _log(f"\n✔ DB ready — {vs.count():,} chunks")

    elapsed = time.monotonic() - t0
    _log(f"\n{'=' * 60}")
    _log(f"  Done in {elapsed:.0f}s  →  {DB}")
    _log(f"{'=' * 60}\n")


if __name__ == "__main__":
    main()

