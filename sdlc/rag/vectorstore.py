"""Persistent Chroma search backed by an atomic, versioned recovery snapshot."""
import hashlib
import json
import logging
import os
import tempfile
from copy import deepcopy
from pathlib import Path
from threading import RLock
from uuid import uuid4
from weakref import finalize

import chromadb
import numpy as np
from chromadb.config import Settings as ChromaSettings
from chromadb.errors import NotFoundError

from ..ingestion.chunking import Chunk, document_id
from ..validation import SearchRequest
from .embeddings import embedding_text, normalize
from .keyword import BM25Index

logger = logging.getLogger(__name__)


def _release_collection(client, name):
    try:
        client.delete_collection(name)
    except Exception:
        # Cleanup must not undo a successfully published snapshot.
        logger.warning("Could not release temporary Chroma collection %s", name)


class VectorStore:
    def __init__(self, path, embedder, rebuild=False):
        self.dir, self.embedder = Path(path), embedder
        self.dir.mkdir(parents=True, exist_ok=True)
        self.chunks, self.history = [], []
        self._lock = RLock()
        self._client = chromadb.PersistentClient(
            path=str((self.dir / "chroma").resolve()),
            settings=ChromaSettings(anonymized_telemetry=False),
        )
        self._close_client = finalize(self, self._client.close)
        self._collection = None
        self._descriptor = None
        self._needs_validation = False
        self._keyword_index = BM25Index([])
        try:
            self._load(rebuild)
        except BaseException:
            self.close()
            raise

    def close(self):
        with self._lock:
            self._close_client()

    @property
    def matrix(self):
        """Return active embeddings in chunk order for snapshots and legacy index readers."""
        with self._lock:
            if self._collection is None:
                return None
            batch_size = self._client.get_max_batch_size()
            vectors = {}
            ids = [chunk.id for chunk in self.chunks]
            for start in range(0, len(ids), batch_size):
                result = self._collection.get(ids=ids[start:start + batch_size], include=["embeddings"])
                vectors.update(zip(result["ids"], result["embeddings"], strict=True))
            return np.asarray([vectors[chunk_id] for chunk_id in ids], dtype="float32")

    def _stage_collection(self, chunks, vectors):
        if not chunks:
            return None
        collection = self._client.create_collection(
            name=f"sdlc-{uuid4().hex}", embedding_function=None,
            configuration={"hnsw": {"space": "cosine"}},
        )
        try:
            batch_size = self._client.get_max_batch_size()
            for start in range(0, len(chunks), batch_size):
                end = start + batch_size
                collection.add(ids=[chunk.id for chunk in chunks[start:end]], embeddings=vectors[start:end])
        except BaseException:
            _release_collection(self._client, collection.name)
            raise
        return collection

    def _activate_collection(self, collection):
        previous = self._collection
        self._collection = collection
        if previous is not None and (collection is None or previous.name != collection.name):
            _release_collection(self._client, previous.name)

    def _load(self, rebuild):
        snapshot = self.dir / "index.npz"
        descriptor = collection_name = None
        matrix = None
        if snapshot.exists():
            with np.load(snapshot, allow_pickle=False) as data:
                self.chunks = [Chunk(**c) for c in json.loads(str(data["chunks"]))]
                matrix = data["vectors"] if self.chunks else None
                self.history = json.loads(str(data["history"])) if "history" in data else []
                descriptor = json.loads(str(data["embedding"])) if "embedding" in data else None
                collection_name = str(data["collection"]) if "collection" in data else None
        elif (self.dir / "chunks.json").exists() and (self.dir / "vectors.npy").exists():
            self.chunks = [Chunk(**c) for c in json.loads((self.dir / "chunks.json").read_text(encoding="utf-8"))]
            matrix = np.load(self.dir / "vectors.npy", allow_pickle=False) if self.chunks else None
        for chunk in self.chunks:
            chunk.metadata.setdefault("doc_id", document_id(chunk.metadata["doc"]))
            chunk.metadata.setdefault("version", 1)
        if not self.chunks:
            self._discard_unused_collections()
            return
        if (matrix.ndim != 2 or len(matrix) != len(self.chunks) or not np.isfinite(matrix).all()
                or len({c.id for c in self.chunks}) != len(self.chunks)):
            raise ValueError("Corrupt index: chunk/vector rows or identifiers are inconsistent")
        self._descriptor = descriptor
        if not rebuild:
            known = self.embedder.metadata
            if descriptor is not None and (
                any(descriptor.get(key) != value for key, value in known.items())
                or descriptor.get("dimensions") != matrix.shape[1]
                or ("dimensions" in known and descriptor != known)
            ):
                self._embedding_mismatch()
            self._needs_validation = descriptor != known
            if self._needs_validation and self.embedder.model_loaded:
                self._validate_embeddings(matrix)
        if collection_name:
            try:
                self._collection = self._client.get_collection(collection_name, embedding_function=None)
            except NotFoundError:
                pass
        if rebuild:
            self._commit(self.chunks, self._embed(self.chunks), self.history)
        elif self._collection is not None and self._collection.count() == len(self.chunks):
            self._keyword_index = BM25Index([embedding_text(chunk) for chunk in self.chunks])
        else:
            self._commit(self.chunks, matrix, self.history, preserve_descriptor=True)
        self._discard_unused_collections()

    @staticmethod
    def _embedding_mismatch():
        raise ValueError("Embedding model/index mismatch. Run 'python cli.py reindex' with the desired embedding configuration.")

    def _validate_embeddings(self, matrix=None):
        if not self._needs_validation:
            return
        if self._descriptor is None:
            # Verify unsigned legacy data by re-embedding it before mixing or searching vectors.
            matrix = self.matrix if matrix is None else matrix
            expected = self._embed(self.chunks)
            if expected.shape != matrix.shape or not np.allclose(expected, matrix, atol=1e-6):
                self._embedding_mismatch()
        elif self._descriptor != self.embedder.signature:
            self._embedding_mismatch()
        self._descriptor = self.embedder.signature
        self._needs_validation = False

    def _discard_unused_collections(self):
        # A crash before or after swapping the snapshot can leave an unused staged collection.
        active = self._collection.name if self._collection is not None else None
        for collection in self._client.list_collections():
            if collection.name.startswith("sdlc-") and collection.name != active:
                _release_collection(self._client, collection.name)

    def _save(self, chunks, matrix, history, collection, descriptor):
        with tempfile.NamedTemporaryFile(dir=self.dir, suffix=".npz", delete=False) as tmp:
            staged = Path(tmp.name)
            try:
                np.savez(tmp, chunks=np.array(json.dumps([c.__dict__ for c in chunks])),
                         vectors=matrix if matrix is not None else np.empty((0, 0), dtype="float32"),
                         history=np.array(json.dumps(history)), embedding=np.array(json.dumps(descriptor)),
                         collection=np.array(collection.name if collection is not None else ""))
                tmp.flush()
                os.fsync(tmp.fileno())
            except BaseException:
                tmp.close()
                staged.unlink(missing_ok=True)
                raise
        try:
            os.replace(staged, self.dir / "index.npz")
        except BaseException:
            staged.unlink(missing_ok=True)
            raise

    def _commit(self, chunks, matrix, history=None, progress=None, *, preserve_descriptor=False):
        history = self.history if history is None else history
        descriptor = self._descriptor if preserve_descriptor else self.embedder.signature
        if progress:
            progress("vector_indexing")
        collection = self._stage_collection(chunks, matrix)
        try:
            if progress:
                progress("bm25_indexing")
            keyword_index = BM25Index([embedding_text(chunk) for chunk in chunks])
            self._save(chunks, matrix, history, collection, descriptor)
        except BaseException:
            if collection is not None:
                _release_collection(self._client, collection.name)
            raise
        self.chunks, self.history = chunks, history
        self._descriptor = descriptor
        self._needs_validation = self._needs_validation and bool(chunks) and preserve_descriptor
        self._keyword_index = keyword_index
        self._activate_collection(collection)

    def _embed(self, chunks):
        vectors = normalize(self.embedder.embed_documents([embedding_text(c) for c in chunks]))
        if vectors.shape != (len(chunks), self.embedder.signature["dimensions"]):
            raise ValueError("Embedder returned invalid vector dimensions")
        return vectors

    def add(self, chunks):
        if not chunks:
            return
        with self._lock:
            self._validate_embeddings()
            vectors = self._embed(chunks)
            existing = self.matrix
            self._commit(self.chunks + chunks, vectors if existing is None else np.vstack([existing, vectors]))

    def replace_doc(self, doc, chunks, progress=None):
        if not chunks:
            raise ValueError("Document contains no extractable text; existing document was preserved")
        with self._lock:
            previous = [c for c in self.chunks if c.metadata.get("doc") == doc]
            version = max((c.metadata.get("version", 1) for c in previous), default=0) + 1
            staged = deepcopy(chunks)
            fallback_hash = hashlib.sha256("\n".join(c.text for c in chunks).encode("utf-8")).hexdigest()
            content_hash = staged[0].metadata.get("content_hash", fallback_hash)
            parsed_hash = staged[0].metadata.get("parsed_hash", fallback_hash)
            duplicates = []
            known = list(self.docs().values())
            for entry in self.history:
                meta = entry["chunks"][0]["metadata"]
                known.append(meta | {"doc": entry["doc"], "version": entry["version"]})
            for other in known:
                if other.get("content_hash") == content_hash or other.get("parsed_hash") == parsed_hash:
                    duplicates.append({"doc_id": other["doc_id"], "doc": other["doc"], "version": other["version"]})
            for chunk in staged:
                chunk.metadata.update(version=version, content_hash=content_hash, parsed_hash=parsed_hash,
                                      duplicate_of=duplicates)
            if progress:
                progress("embedding_generation")
            self._validate_embeddings()
            vectors = self._embed(staged)
            keep = [i for i, c in enumerate(self.chunks) if c.metadata.get("doc") != doc]
            matrix = np.vstack([self.matrix[keep], vectors]) if keep else vectors
            history = deepcopy(self.history)
            if previous:
                history.append({"doc": doc, "version": previous[0].metadata.get("version", 1),
                                "chunks": deepcopy([c.__dict__ for c in previous])})
            self._commit([self.chunks[i] for i in keep] + staged, matrix, history, progress)

    def delete_doc(self, doc):
        with self._lock:
            keep = [i for i, c in enumerate(self.chunks) if c.metadata.get("doc") != doc]
            removed = len(self.chunks) - len(keep)
            history = [entry for entry in self.history if entry["doc"] != doc]
            if removed or len(history) != len(self.history):
                self._commit([self.chunks[i] for i in keep], self.matrix[keep] if keep else None, history,
                             preserve_descriptor=True)
            return removed

    def docs(self):
        with self._lock:
            out = {}
            for chunk in self.chunks:
                meta = chunk.metadata
                info = out.setdefault(meta["doc"], {"doc": meta["doc"], "doc_id": meta["doc_id"],
                    "doc_type": meta.get("doc_type"), "version": meta.get("version", 1),
                    "content_hash": meta.get("content_hash"), "parsed_hash": meta.get("parsed_hash"),
                    "duplicate_of": meta.get("duplicate_of", []), "chunks": 0})
                info["chunks"] += 1
            return out

    def indexing_status(self, doc):
        with self._lock:
            if not any(chunk.metadata.get("doc") == doc for chunk in self.chunks):
                return {"vector": "not_indexed", "bm25": "not_indexed"}
            vector_ready = self._collection is not None and self._collection.count() == len(self.chunks)
            bm25_ready = len(self._keyword_index.documents) == len(self.chunks)
            return {
                "vector": "ready" if vector_ready else "not_indexed",
                "bm25": "ready" if bm25_ready else "not_indexed",
            }

    def versions(self, doc):
        with self._lock:
            rows = []
            for entry in self.history:
                if entry["doc"] == doc:
                    meta = entry["chunks"][0]["metadata"]
                    rows.append({"version": entry["version"], "content_hash": meta.get("content_hash"),
                                 "chunks": len(entry["chunks"]), "active": False})
            current = self.docs().get(doc)
            if current is not None:
                rows.append({"version": current["version"], "content_hash": current["content_hash"],
                             "chunks": current["chunks"], "active": True})
            return rows

    def get_chunk(self, chunk_id):
        with self._lock:
            for chunk in self.chunks:
                if chunk.id == chunk_id:
                    return deepcopy(chunk)
            for entry in self.history:
                for chunk in entry["chunks"]:
                    if chunk["id"] == chunk_id:
                        return Chunk(**deepcopy(chunk))
        return None

    def all_chunks(self, filters=None):
        with self._lock:
            return [deepcopy(c) for c in self.chunks if self._match(c.metadata, filters)]

    @staticmethod
    def _match(meta, filters):
        for key, value in (filters or {}).items():
            actual = meta.get(key)
            allowed = value if isinstance(value, (list, tuple, set)) else [value]
            if isinstance(actual, (list, tuple, set)):
                if not set(actual).intersection(allowed):
                    return False
            elif actual not in allowed:
                return False
        return True

    def rankings(self, query, limit=40, filters=None, vector=True, keyword=True, min_vector_score=0):
        with self._lock:
            eligible = [i for i, c in enumerate(self.chunks) if self._match(c.metadata, filters)]
            dense, lexical = [], []
            if vector and self._collection is not None and eligible and limit > 0:
                self._validate_embeddings()
                q = normalize([self.embedder.embed_query(query)])[0]
                if q.any():
                    by_id = {self.chunks[i].id: self.chunks[i] for i in eligible}
                    result = self._collection.query(
                        query_embeddings=[q.tolist()], ids=list(by_id),
                        n_results=min(limit, len(by_id)), include=["distances"],
                    )
                    matches = [(by_id[chunk_id], 1.0 - distance) for chunk_id, distance in
                               zip(result["ids"][0], result["distances"][0], strict=True)]
                    dense = sorted(((chunk, score) for chunk, score in matches if score > min_vector_score),
                                   key=lambda item: (-item[1], item[0].id))
            if keyword and eligible:
                scores = self._keyword_index.scores(query, eligible)
                lexical = [(self.chunks[eligible[i]], float(scores[i]))
                           for i in sorted(range(len(eligible)), key=lambda i: (-scores[i], self.chunks[eligible[i]].id))
                           if scores[i] > 0][:limit]
            return dense, lexical

    def search(self, query, k=6, filters=None):
        request = SearchRequest(query=query, k=k)
        return self.rankings(request.query, k, filters, keyword=False)[0]
