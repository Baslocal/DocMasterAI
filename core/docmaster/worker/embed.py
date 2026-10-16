"""Stage 5 — Vector indexing (Phase 3, Stage 5).

Chunks the merged OCR text (512 tokens, 64 overlap) and embeds each chunk with
``nomic-embed-text`` via Ollama → 768-dim vectors upserted into
``dm_core.embeddings`` (ON CONFLICT DO UPDATE for reprocessing).

Offline fallback: when Ollama is unreachable, a deterministic hash embedding
keeps the table populated (so the IVFFlat index remains buildable and the
schema contract holds); genuine semantic search still requires the runtime and
the query path checks availability before using vector similarity.
"""

from __future__ import annotations

import hashlib
import importlib.util
import math
from typing import Optional

from .. import db
from ..logging_setup import get_logger
from ..mind import resolve_embed_provider

_log = get_logger("docmaster.worker.embed")

EMBED_DIM = 768


def _have(mod: str) -> bool:
    return importlib.util.find_spec(mod) is not None


def chunk_text(text: str, chunk_size: int = 512, overlap: int = 64) -> list[str]:
    text = (text or "").strip()
    if not text:
        return []
    if _have("langchain_text_splitters"):
        try:
            from langchain_text_splitters import RecursiveCharacterTextSplitter  # type: ignore

            length_fn = _token_length_fn()
            splitter = RecursiveCharacterTextSplitter(
                chunk_size=chunk_size,
                chunk_overlap=overlap,
                length_function=length_fn,
                separators=["\n\n", "\n", ". ", " ", ""],
            )
            return [c for c in splitter.split_text(text) if c.strip()]
        except Exception as exc:
            _log.warning("splitter_failed", error=str(exc))
    return _char_chunks(text, chunk_size, overlap)


def _token_length_fn():
    if _have("tiktoken"):
        try:
            import tiktoken  # type: ignore

            enc = tiktoken.get_encoding("cl100k_base")
            return lambda t: len(enc.encode(t))
        except Exception:
            pass
    # Approximate tokens as ~4 chars/token.
    return lambda t: max(1, len(t) // 4)


def _char_chunks(text: str, chunk_size: int, overlap: int) -> list[str]:
    # chunk_size is in tokens; approximate 4 chars/token.
    size = max(64, chunk_size * 4)
    step = max(1, size - overlap * 4)
    return [text[i : i + size] for i in range(0, len(text), step) if text[i : i + size].strip()]


def _deterministic_embedding(text: str) -> list[float]:
    """Stable 768-dim unit vector from the text (offline fallback)."""
    vec: list[float] = []
    counter = 0
    while len(vec) < EMBED_DIM:
        h = hashlib.sha256(f"{counter}:{text}".encode("utf-8")).digest()
        for b in h:
            vec.append((b - 127.5) / 127.5)
            if len(vec) >= EMBED_DIM:
                break
        counter += 1
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


async def embed_and_store(
    document_id: str, text: str, chunk_size: int = 512, overlap: int = 64
) -> dict[str, int]:
    chunks = chunk_text(text, chunk_size, overlap)
    if not chunks:
        return {"chunks": 0, "embedded": 0}

    # Embeddings are ALWAYS local (768-dim nomic-embed-text) regardless of the
    # active chat provider — the registry hard-pins this.
    embedder = await resolve_embed_provider()
    online = await embedder.is_available()
    embedded = 0
    async with db.get_pool().acquire() as conn:
        for idx, chunk in enumerate(chunks):
            try:
                if online:
                    vector = await embedder.embed(chunk)
                else:
                    vector = _deterministic_embedding(chunk)
            except Exception as exc:
                _log.warning("embed_chunk_failed", chunk=idx, error=str(exc))
                continue
            vec_literal = "[" + ",".join(f"{v:.6f}" for v in vector) + "]"
            await conn.execute(
                """
                INSERT INTO dm_core.embeddings (document_id, chunk_index, chunk_text, embedding)
                VALUES ($1, $2, $3, $4::vector)
                ON CONFLICT (document_id, chunk_index)
                DO UPDATE SET chunk_text = EXCLUDED.chunk_text, embedding = EXCLUDED.embedding
                """,
                document_id,
                idx,
                chunk[:4000],
                vec_literal,
            )
            embedded += 1
    _log.info("embed_stored", document_id=document_id, chunks=len(chunks), embedded=embedded, online=online)
    return {"chunks": len(chunks), "embedded": embedded}
