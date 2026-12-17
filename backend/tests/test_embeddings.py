import numpy as np

from app.embeddings import HashingEmbedder, chunk_text


def test_similar_texts_score_higher():
    e = HashingEmbedder(384)
    q, a, b = e.embed(["nitrile gloves invoice", "Invoice for Nitrile gloves (100 pcs) x 10", "Office chair ergonomic delivery"])
    assert np.dot(q, a) > np.dot(q, b)
    assert abs(np.linalg.norm(a) - 1) < 1e-5


def test_chunking_respects_size():
    text = "\n".join(f"line {i} " + "x" * 50 for i in range(200))
    chunks = chunk_text(text, 1200)
    assert len(chunks) > 5 and all(len(c) <= 1400 for c in chunks)
