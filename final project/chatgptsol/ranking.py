"""Semantic similarity against the approved question, using title and abstract."""
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def model():
    from sentence_transformers import SentenceTransformer

    path = Path(__file__).with_name("model")
    return SentenceTransformer(str(path), device="cpu", local_files_only=True)


def rank(question, papers):
    if not papers:
        return []
    texts = [question] + [p["title"] + "\n" + p["abstract"] for p in papers]
    vectors = model().encode(texts, normalize_embeddings=True, show_progress_bar=False)
    return (vectors[1:] @ vectors[0]).tolist()
