"""Chunking and the deterministic offline embedding fallback."""

import math

from docmaster.worker import embed


def test_chunking_nonempty():
    text = ("Land registry deed. " * 200).strip()
    chunks = embed.chunk_text(text, chunk_size=128, overlap=16)
    assert len(chunks) >= 1
    assert all(c.strip() for c in chunks)


def test_empty_text_yields_no_chunks():
    assert embed.chunk_text("") == []


def test_deterministic_embedding_dimension_and_norm():
    v = embed._deterministic_embedding("hello world")
    assert len(v) == embed.EMBED_DIM == 768
    norm = math.sqrt(sum(x * x for x in v))
    assert abs(norm - 1.0) < 1e-6  # unit vector


def test_deterministic_embedding_is_stable():
    assert embed._deterministic_embedding("x") == embed._deterministic_embedding("x")
    assert embed._deterministic_embedding("x") != embed._deterministic_embedding("y")
