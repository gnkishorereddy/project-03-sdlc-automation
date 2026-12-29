"""Explicit embedding backends and persistent compatibility descriptors."""
import hashlib
import re
from pathlib import Path
from abc import abstractmethod
from functools import lru_cache
from threading import Lock

import numpy as np
from langchain_core.embeddings import Embeddings

PINNED_MODELS = {
    "BAAI/bge-small-en-v1.5": ("5c38ec7c405ec4b44b94cc5a9bb96e735b38267a", 384),
    "sentence-transformers/all-MiniLM-L6-v2": ("1110a243fdf4706b3f48f1d95db1a4f5529b4d41", 384),
}
_embedder_lock = Lock()


def normalize(vectors):
    vectors = np.asarray(vectors, dtype="float32")
    if vectors.ndim != 2 or not np.isfinite(vectors).all():
        raise ValueError("Embedder returned invalid vectors")
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return vectors / np.maximum(norms, 1e-12)


def embedding_text(chunk):
    path = chunk.metadata.get("heading_path") or [chunk.metadata.get("section", "")]
    return " > ".join(path) + "\n" + chunk.text


class Embedder(Embeddings):
    @abstractmethod
    def embed(self, texts): ...

    @property
    @abstractmethod
    def signature(self): ...

    @property
    def metadata(self):
        return self.signature

    @property
    def model_loaded(self):
        return True

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self.embed(texts).tolist() if texts else []

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


class SBERTEmbedder(Embedder):
    def __init__(self, model, revision=None, batch_size=32):
        self.model_name, self.revision, self.batch_size = model, revision, batch_size
        self._model = None
        self._lock = Lock()
        self._metadata = {"backend": "sbert", "model": model, "normalized": True,
                          "input_format": "heading-path-v1", "pooling": "mean-window-v1"}
        if not Path(model).is_dir() and revision and re.fullmatch(r"[0-9a-fA-F]{40,64}", revision):
            self._metadata["revision"] = revision
        pinned = PINNED_MODELS.get(model)
        if pinned and self._metadata.get("revision") == pinned[0]:
            self._metadata["dimensions"] = pinned[1]

    def _load_model(self):
        with self._lock:
            if self._model is None:
                model, resolved = self._initialize_model()
                if any(resolved[key] != value for key, value in self._metadata.items()):
                    raise ValueError("Loaded embedding model does not match its configured revision or dimensions")
                self._metadata = resolved
                self._model = model
            return self._model

    def _initialize_model(self):
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as error:
            raise ValueError("Install sentence-transformers to use Hugging Face embeddings") from error
        model = SentenceTransformer(self.model_name, revision=self.revision, device="cpu")
        dimension = getattr(model, "get_embedding_dimension", None) or model.get_sentence_embedding_dimension
        first = model[0]
        config = getattr(getattr(first, "auto_model", None), "config", None)
        revision = getattr(config, "_commit_hash", None)
        root = Path(self.model_name)
        if revision is None and root.is_dir():
            digest = hashlib.sha256()
            for file in sorted(root.rglob("*")):
                if file.is_file() and file.suffix in {".json", ".bin", ".safetensors", ".model", ".txt"}:
                    digest.update(str(file.relative_to(root)).encode("utf-8"))
                    with file.open("rb") as stream:
                        for block in iter(lambda: stream.read(1024 * 1024), b""):
                            digest.update(block)
            revision = "local-" + digest.hexdigest()
        revision = revision or self._metadata.get("revision")
        if revision is None:
            raise ValueError("Cannot identify the Hugging Face model revision.")
        return model, self._metadata | {"revision": revision, "dimensions": dimension()}

    @property
    def metadata(self):
        return self._metadata.copy()

    @property
    def model_loaded(self):
        return self._model is not None

    @property
    def signature(self):
        if "dimensions" not in self._metadata:
            self._load_model()
        return self.metadata

    def embed(self, texts):
        model = self._load_model()
        # Pool long inputs over tokenizer windows instead of silently dropping the tail.
        windows, counts = [], []
        capacity = model.max_seq_length - model.tokenizer.num_special_tokens_to_add(pair=False)
        if capacity < 1:
            raise ValueError("Semantic model has an invalid maximum sequence length")
        for text in texts:
            ids = model.tokenizer.encode(text, add_special_tokens=False)
            parts = [ids[i:i + capacity] for i in range(0, len(ids), capacity)] or [[]]
            windows.extend(model.tokenizer.decode(part, skip_special_tokens=True) for part in parts)
            counts.append(len(parts))
        vectors = normalize(model.encode(windows, normalize_embeddings=True, batch_size=self.batch_size))
        result, offset = [], 0
        for count in counts:
            result.append(vectors[offset:offset + count].mean(axis=0))
            offset += count
        return normalize(result)


@lru_cache(maxsize=None)
def _sbert_embedder(model, revision, batch_size):
    return SBERTEmbedder(model, revision, batch_size)


def get_embedder(settings):
    if settings.embedding_backend != "sbert":
        raise ValueError(f"Unsupported embedding backend: {settings.embedding_backend!r}. Use sbert.")
    revision = settings.sbert_revision or PINNED_MODELS.get(settings.sbert_model, (None, 0))[0]
    with _embedder_lock:
        return _sbert_embedder(settings.sbert_model, revision, settings.embedding_batch_size)
