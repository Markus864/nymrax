"""Hybrid RAG "neural memory" over the vault: semantic + keyword + recency, source-verified.

This sits next to the plain keyword search in :mod:`nymrax.memory.vault`; it does not
replace it. A question is answered from two retrievers at once and the results are fused:

    semantic_search(query)   -+
                              +-> dedup by note -> fuse (0.65 semantic + 0.35 keyword
    keyword search           -+                     + small both-hit bonus + recency)
                                                    -> verify_against_sources()

Design rules (the same ones the private system this was ported from runs on):

* Never deletes, moves or rewrites a vault note. The only files written are the index
  artifacts under ``<vault>/07-Agent-Memory/Neural-Memory/``.
* Never embeds anything that looks like a secret (whole notes and single chunks are both
  checked, and note files whose *names* look secret-bearing are skipped).
* Local first. Embedding backends are auto-selected, best first:

  1. ``sentence_transformers`` (``all-MiniLM-L6-v2``), needs ``pip install sentence-transformers``
  2. ``ollama`` (``nomic-embed-text`` through a local Ollama daemon)
  3. ``deterministic``: a stdlib hash bag-of-words embedding, dimension 256. Low quality, always
     available, used in demo mode and in the tests so nothing touches the network.

* Chunks are 800 characters with 120 overlap, paragraph-aware, and carry their source path and
  line range so a hit can be checked against the live note before it is quoted.
* The index is a brute-force cosine search over a ``.npy`` matrix (``.jsonl`` if numpy is not
  installed). A vault of tens of thousands of chunks is still milliseconds; no vector database.
* Reindexing is incremental: a note is re-embedded only when its modification time or size
  changed, and notes that disappeared are dropped. Changing the embedding model forces a
  full rebuild (vectors from different models cannot be mixed).

Public API::

    build_index(*, force=False, backend=None, vault_path=None) -> dict   # stats
    has_index(vault_path=None) -> bool
    index_stats(vault_path=None) -> dict | None
    hybrid_retrieve(query, ...) -> dict
    verify_against_sources(result, ...) -> dict
    search(query, limit=5) -> [{path, text, score, verified}]
    context_for(query, limit=3) -> str
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from .. import config
from . import vault

log = logging.getLogger("nymrax.memory.neural")

INDEX_SUBDIR = "07-Agent-Memory/Neural-Memory"
_MANIFEST = "neural_index.json"
_VECTORS_NPY = "neural_vectors.npy"
_VECTORS_JSONL = "neural_vectors.jsonl"
_CHUNKS = "neural_chunks.jsonl"

CHUNK_CHARS = 800
CHUNK_OVERLAP = 120
DETERMINISTIC_DIM = 256
OLLAMA_MODEL = "nomic-embed-text"
ST_MODEL = "all-MiniLM-L6-v2"

SEMANTIC_WEIGHT = 0.65
KEYWORD_WEIGHT = 0.35
BOTH_BONUS = 0.05
RECENCY_WEIGHT = 0.05
SEMANTIC_FLOOR = 0.15  # cosine below this is noise, not a match
RECENCY_HALF_LIFE_DAYS = 180.0
_SNIPPET_CHARS = 480
_MAX_NOTE_BYTES = 2_000_000

_SKIP_DIRS = {"approvals", ".obsidian", ".git", ".trash", "node_modules", "neural-memory"}
_SECRET_FILENAME = re.compile(
    r"(secret|credential|passw(or)?d|\.env|token|api[_-]?key|private[_-]?key|id_rsa)", re.I)

# Defense in depth: a chunk matching any of these is never embedded, even inside a safe note.
_BODY_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in [
        r"-----BEGIN [A-Z ]+PRIVATE KEY-----",
        r"\bAKIA[0-9A-Z]{16}\b",
        r"\bASIA[0-9A-Z]{16}\b",
        r"\bghp_[A-Za-z0-9]{30,}\b",
        r"\bgho_[A-Za-z0-9]{30,}\b",
        r"\bsk-[A-Za-z0-9]{20,}\b",
        r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b",
        r"(?i)\b(?:api[_-]?key|secret|password|passwd|token)\s*[:=]\s*['\"]?[A-Za-z0-9_/\+=\-]{16,}['\"]?",
    ]
)


def looks_like_secret(text: str) -> bool:
    return bool(text) and any(p.search(text) for p in _BODY_SECRET_PATTERNS)


# --------------------------------------------------------------------------- backends

@dataclass
class EmbeddingBackend:
    """A chosen embedder. ``embed(texts)`` returns one L2-normalised vector per text."""

    name: str
    model: str
    dim: int
    embed: Callable[[list[str]], list[list[float]]]
    is_local: bool = True
    notes: str = ""


def _l2_normalize(vec: list[float]) -> list[float]:
    s = math.sqrt(sum(x * x for x in vec))
    return vec if s <= 0 else [x / s for x in vec]


def deterministic_embed(texts: list[str], *, dim: int = DETERMINISTIC_DIM) -> list[list[float]]:
    """Hash each token into ``dim`` buckets (five buckets per token, signed), then L2-normalise.

    Reproducible, offline, dependency-free. Much weaker than a real model, but enough for
    tests and as a fallback that never fails.
    """
    out: list[list[float]] = []
    for text in texts:
        vec = [0.0] * dim
        toks = re.findall(r"[A-Za-z0-9_]{2,}", (text or "").lower())
        if not toks:
            out.append(vec)
            continue
        for tok in toks:
            h = hashlib.sha1(tok.encode("utf-8")).digest()
            for i in range(0, 20, 4):
                bucket = int.from_bytes(h[i:i + 4], "big") % dim
                sign = 1.0 if h[(i + 4) % 20] & 1 else -1.0
                vec[bucket] += sign
        out.append(_l2_normalize(vec))
    return out


def _deterministic_backend(dim: int = DETERMINISTIC_DIM) -> EmbeddingBackend:
    return EmbeddingBackend(
        name="deterministic", model=f"sha1-bow-{dim}", dim=dim,
        embed=lambda ts, _d=dim: deterministic_embed(ts, dim=_d),
        notes="Hash-based bag-of-words. Offline, fast, low semantic quality.")


def _sentence_transformers_backend(model: str = ST_MODEL) -> Optional[EmbeddingBackend]:
    try:
        from sentence_transformers import SentenceTransformer  # type: ignore  # lazy, optional
    except Exception:  # noqa: BLE001
        return None
    try:
        st = SentenceTransformer(model)
        dim = int(len(st.encode(["probe"], normalize_embeddings=True)[0]))
    except Exception as exc:  # noqa: BLE001
        log.warning("sentence-transformers model %s did not load: %s", model, exc)
        return None

    def _embed(texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return [[float(x) for x in v] for v in st.encode(list(texts), normalize_embeddings=True)]

    return EmbeddingBackend("sentence_transformers", model, dim, _embed,
                            notes="Local sentence-transformers model.")


def _ollama_backend(model: str = OLLAMA_MODEL, probe_timeout: float = 6.0) -> Optional[EmbeddingBackend]:
    """Embed through a local Ollama daemon over its HTTP API (standard library only)."""
    host = os.environ.get("OLLAMA_HOST", "").strip() or "http://127.0.0.1:11434"
    if "://" not in host:
        host = "http://" + host
    url = host.rstrip("/") + "/api/embeddings"

    def _one(text: str, timeout: float) -> list[float]:
        req = urllib.request.Request(
            url, data=json.dumps({"model": model, "prompt": text}).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - local daemon
            return [float(x) for x in json.loads(resp.read().decode("utf-8")).get("embedding") or []]

    try:
        dim = len(_one("probe", probe_timeout))
    except (urllib.error.URLError, OSError, ValueError, TimeoutError) as exc:
        log.info("Ollama embeddings unavailable for %s: %s", model, exc)
        return None
    if not dim:
        return None

    def _embed(texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for t in texts:
            try:
                v = _one(t or "", 60.0)
                out.append(_l2_normalize(v) if v else [0.0] * dim)
            except Exception as exc:  # noqa: BLE001
                log.warning("Ollama embed call failed: %s", exc)
                out.append([0.0] * dim)  # keeps rows aligned; scores 0
        return out

    return EmbeddingBackend("ollama", model, dim, _embed, notes=f"Local Ollama embeddings via {host}.")


_BACKEND_CACHE: dict[str, EmbeddingBackend] = {}


def reset_backend_cache() -> None:
    _BACKEND_CACHE.clear()


def select_backend(prefer: Optional[str] = None) -> EmbeddingBackend:
    """Pick an embedding backend.

    Order of precedence for ``prefer``: the argument, ``NYMRAX_EMBED_BACKEND``, the
    ``memory.neural.backend`` config key. With none of those set: demo mode uses the
    deterministic backend; otherwise sentence_transformers, then ollama, then deterministic.
    A preferred backend that cannot be built falls through the same list; this never raises.
    """
    s = config.load()
    prefer = (prefer or os.environ.get("NYMRAX_EMBED_BACKEND", "").strip()
              or str(s.get("memory.neural.backend") or "").strip() or None)
    if prefer is None and s.demo:
        prefer = "deterministic"
    key = prefer or "auto"
    if key in _BACKEND_CACHE:
        return _BACKEND_CACHE[key]
    order = [prefer] if prefer else []
    order += [c for c in ("sentence_transformers", "ollama", "deterministic") if c not in order]
    st_model = str(s.get("memory.neural.st_model") or ST_MODEL)
    ollama_model = str(s.get("memory.neural.ollama_model") or OLLAMA_MODEL)
    chosen: Optional[EmbeddingBackend] = None
    for name in order:
        if name == "sentence_transformers":
            chosen = _sentence_transformers_backend(st_model)
        elif name == "ollama":
            chosen = _ollama_backend(ollama_model)
        elif name == "deterministic":
            chosen = _deterministic_backend()
        else:
            log.warning("unknown embedding backend %r", name)
        if chosen is not None:
            break
    chosen = chosen or _deterministic_backend()
    _BACKEND_CACHE[key] = chosen
    return chosen


# --------------------------------------------------------------------------- chunking

def chunk_text(text: str, *, chunk_chars: int = CHUNK_CHARS,
               overlap: int = CHUNK_OVERLAP) -> list[dict[str, Any]]:
    """Split text into ~``chunk_chars`` windows, closing on a paragraph break once a chunk is
    70% full. The next chunk starts with the last ``overlap`` characters of the previous one.
    Returns ``{"text", "line_start", "line_end"}`` with 1-indexed lines.
    """
    if not text:
        return []
    chunk_chars = max(200, int(chunk_chars))
    overlap = max(0, min(int(overlap), chunk_chars // 2))
    lines = text.splitlines()
    if not lines:
        return []
    chunks: list[dict[str, Any]] = []
    buf: list[str] = []
    start_line = 1
    buf_chars = 0
    cur_line = 0
    for i, line in enumerate(lines, start=1):
        cur_line = i
        buf.append(line)
        buf_chars += len(line) + 1
        soft = buf_chars >= int(chunk_chars * 0.7)
        para_break = line.strip() == "" and len(buf) > 1
        if (soft and para_break) or buf_chars >= chunk_chars:
            body = "\n".join(buf).strip("\n")
            if body.strip():
                chunks.append({"text": body, "line_start": start_line, "line_end": cur_line})
            if overlap > 0 and chunks:
                tail = body[-overlap:]
                buf = [tail] if tail else []
                buf_chars = len(tail)
                start_line = max(1, cur_line - tail.count("\n"))
            else:
                buf, buf_chars, start_line = [], 0, cur_line + 1
    if buf:
        body = "\n".join(buf).strip("\n")
        if body.strip():
            chunks.append({"text": body, "line_start": start_line, "line_end": max(start_line, cur_line)})
    return chunks


def _chunk_id(rel: str, idx: int, text: str) -> str:
    h = hashlib.sha1()
    for part in (rel, str(idx), text[:64]):
        h.update(part.encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()[:24]


def chunk_note(rel: str, title: str, body: str, modified: float, *,
               chunk_chars: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> tuple[list[dict[str, Any]], int]:
    """Chunk one note. Returns ``(chunks, skipped_secret_chunks)``."""
    if not body.strip():
        return [], 0
    pieces = chunk_text(body, chunk_chars=chunk_chars, overlap=overlap)
    out: list[dict[str, Any]] = []
    skipped = 0
    for idx, c in enumerate(pieces):
        if looks_like_secret(c["text"]):
            skipped += 1
            continue
        out.append({
            "chunk_id": _chunk_id(rel, idx, c["text"]), "relative_path": rel, "title": title,
            "line_start": int(c["line_start"]), "line_end": int(c["line_end"]),
            "text": c["text"], "modified": float(modified),
        })
    return out, skipped


# --------------------------------------------------------------------------- vault walking

def _root(vault_path: Optional[str | Path] = None) -> Path:
    return Path(vault_path).expanduser() if vault_path else vault.root()


def _index_dir(vault_path: Optional[str | Path] = None) -> Path:
    return _root(vault_path) / INDEX_SUBDIR


def _title_of(text: str, path: Path) -> str:
    for line in text.splitlines()[:30]:
        if line.startswith("# "):
            return line[2:].strip() or path.stem
    return path.stem


def iter_notes(root: Path) -> list[Path]:
    """Safe note files: markdown, not in a skipped folder, not secret-named, not huge."""
    out: list[Path] = []
    if not root.exists():
        return out
    for p in root.rglob("*.md"):
        rel_parts = [x.lower() for x in p.relative_to(root).parts[:-1]]
        if any(part in _SKIP_DIRS or part.startswith(".") for part in rel_parts):
            continue
        if _SECRET_FILENAME.search(p.name):
            continue
        try:
            if p.stat().st_size > _MAX_NOTE_BYTES:
                continue
        except OSError:
            continue
        out.append(p)
    return sorted(out)


def _rel(root: Path, p: Path) -> str:
    return str(p.relative_to(root)).replace("\\", "/")


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""


# --------------------------------------------------------------------------- index storage

def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _write_vectors(idx_dir: Path, vectors: list[list[float]], dim: int) -> tuple[str, str]:
    try:
        import numpy as np  # lazy, optional
        arr = np.array(vectors, dtype="float32").reshape(len(vectors), dim)
        tmp = idx_dir / "neural_vectors.tmp.npy"
        np.save(tmp, arr, allow_pickle=False)
        os.replace(tmp, idx_dir / _VECTORS_NPY)
        (idx_dir / _VECTORS_JSONL).unlink(missing_ok=True)
        return _VECTORS_NPY, "npy"
    except ImportError:
        data = "".join(json.dumps([float(x) for x in v]) + "\n" for v in vectors).encode("utf-8")
        _atomic_write(idx_dir / _VECTORS_JSONL, data)
        (idx_dir / _VECTORS_NPY).unlink(missing_ok=True)
        return _VECTORS_JSONL, "jsonl"


def _read_vectors(idx_dir: Path, filename: str, fmt: str) -> list[list[float]]:
    path = idx_dir / filename
    if fmt == "npy":
        import numpy as np  # lazy, optional
        return np.load(path, allow_pickle=False).astype("float64").tolist()
    out: list[list[float]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append([float(x) for x in json.loads(line)])
    return out


@dataclass
class NeuralMemoryIndex:
    backend_name: str
    backend_model: str
    dim: int
    chunks: list[dict[str, Any]] = field(default_factory=list)
    vectors: list[list[float]] = field(default_factory=list)
    files: dict[str, dict[str, Any]] = field(default_factory=dict)  # rel -> mtime/size/chunks/skipped
    vault_root: str = ""
    built_at: float = 0.0
    vectors_format: str = "npy"
    _matrix: Any = field(default=None, repr=False, compare=False)

    def stats(self) -> dict[str, Any]:
        return {
            "backend": self.backend_name, "model": self.backend_model, "dim": self.dim,
            "chunks": len(self.chunks), "notes": len(self.files),
            "skipped_secret_chunks": sum(int(f.get("skipped", 0)) for f in self.files.values()),
            "built_at": self.built_at, "vectors_format": self.vectors_format,
        }

    def save(self, vault_path: Optional[str | Path] = None) -> dict[str, Any]:
        d = _index_dir(vault_path)
        d.mkdir(parents=True, exist_ok=True)
        _atomic_write(d / _CHUNKS, "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in self.chunks).encode("utf-8"))
        vec_name, fmt = _write_vectors(d, self.vectors, self.dim)
        self.vectors_format = fmt
        manifest = {"version": 2, "backend": self.backend_name, "model": self.backend_model, "dim": self.dim,
                    "vectors_file": vec_name, "vectors_format": fmt, "chunks_file": _CHUNKS,
                    "built_at": self.built_at, "files": self.files}
        _atomic_write(d / _MANIFEST, json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8"))
        return self.stats()

    @classmethod
    def load(cls, vault_path: Optional[str | Path] = None) -> Optional["NeuralMemoryIndex"]:
        d = _index_dir(vault_path)
        mpath = d / _MANIFEST
        if not mpath.exists():
            return None
        try:
            m = json.loads(mpath.read_text(encoding="utf-8"))
            chunks = [json.loads(line) for line in (d / m.get("chunks_file", _CHUNKS)).read_text(
                encoding="utf-8").splitlines() if line.strip()]
            vectors = _read_vectors(d, m.get("vectors_file", _VECTORS_NPY), m.get("vectors_format", "npy"))
        except Exception as exc:  # noqa: BLE001
            log.warning("neural index unreadable, ignoring it: %s", exc)
            return None
        if len(chunks) != len(vectors):
            log.warning("neural index is inconsistent (%d chunks, %d vectors); rebuild it", len(chunks), len(vectors))
            return None
        return cls(str(m.get("backend", "unknown")), str(m.get("model", "unknown")), int(m.get("dim", 0)),
                   chunks, vectors, dict(m.get("files") or {}), str(_root(vault_path)),
                   float(m.get("built_at") or 0.0), str(m.get("vectors_format") or "npy"))

    def search(self, query_vec: list[float], top_k: int = 10) -> list[dict[str, Any]]:
        """Brute-force cosine similarity against every chunk."""
        if not self.vectors or not query_vec or top_k <= 0:
            return []
        try:
            import numpy as np  # lazy, optional
            if self._matrix is None:
                self._matrix = np.array(self.vectors, dtype="float32")
            qv = np.array(query_vec, dtype="float32")
            denom = np.linalg.norm(self._matrix, axis=1) * float(np.linalg.norm(qv))
            denom[denom == 0] = 1.0
            sims = (self._matrix @ qv) / denom
            order = [int(i) for i in np.argsort(-sims)[:top_k]]
            return [{**self.chunks[i], "semantic_score": round(float(sims[i]), 4)} for i in order]
        except ImportError:
            pass
        sims = [_cosine(query_vec, v) for v in self.vectors]
        order = sorted(range(len(sims)), key=lambda i: sims[i], reverse=True)[:top_k]
        return [{**self.chunks[i], "semantic_score": round(float(sims[i]), 4)} for i in order]


def _cosine(a: list[float], b: list[float]) -> float:
    n = min(len(a), len(b))
    dot = sum(a[i] * b[i] for i in range(n))
    na = math.sqrt(sum(x * x for x in a[:n]))
    nb = math.sqrt(sum(x * x for x in b[:n]))
    return 0.0 if na <= 0 or nb <= 0 else dot / (na * nb)


# --------------------------------------------------------------------------- building

def build_index(*, force: bool = False, backend: Optional[EmbeddingBackend] = None,
                vault_path: Optional[str | Path] = None, save: bool = True) -> dict[str, Any]:
    """Build or incrementally update the index. Returns stats plus what changed.

    A note is re-embedded only when its modification time or size changed since the last run.
    Notes that no longer exist are dropped. A different embedding backend or model than the
    stored index forces a full rebuild.
    """
    backend = backend or select_backend()
    root = _root(vault_path)
    prev = None if force else NeuralMemoryIndex.load(vault_path)
    if prev is not None and (prev.backend_name, prev.backend_model, prev.dim) != (backend.name, backend.model, backend.dim):
        log.info("embedding backend changed (%s -> %s); full rebuild", prev.backend_name, backend.name)
        prev = None

    keep_by_rel: dict[str, list[int]] = {}
    if prev is not None:
        for i, c in enumerate(prev.chunks):
            keep_by_rel.setdefault(c["relative_path"], []).append(i)

    files: dict[str, dict[str, Any]] = {}
    new_chunks: list[dict[str, Any]] = []
    kept_chunks: list[dict[str, Any]] = []
    kept_vectors: list[list[float]] = []
    added = updated = unchanged = 0
    seen: set[str] = set()

    for p in iter_notes(root):
        rel = _rel(root, p)
        seen.add(rel)
        try:
            st = p.stat()
        except OSError:
            continue
        old = prev.files.get(rel) if prev else None
        if old and abs(float(old.get("mtime", -1)) - st.st_mtime) < 1e-6 and int(old.get("size", -1)) == st.st_size:
            files[rel] = old
            for i in keep_by_rel.get(rel, []):
                kept_chunks.append(prev.chunks[i])  # type: ignore[union-attr]
                kept_vectors.append(prev.vectors[i])  # type: ignore[union-attr]
            unchanged += 1
            continue
        text = _read(p)
        entry = {"mtime": st.st_mtime, "size": st.st_size, "chunks": 0, "skipped": 0}
        if looks_like_secret(text[:4000]):
            entry["skipped"] = 1  # whole note looks like a secret dump: recorded, never embedded
        else:
            chunks, skipped = chunk_note(rel, _title_of(text, p), text, st.st_mtime)
            entry["chunks"], entry["skipped"] = len(chunks), skipped
            new_chunks.extend(chunks)
        files[rel] = entry
        if old:
            updated += 1
        else:
            added += 1

    removed = len([r for r in (prev.files if prev else {}) if r not in seen])

    new_vectors: list[list[float]] = []
    for i in range(0, len(new_chunks), 64):
        batch = [c["text"] for c in new_chunks[i:i + 64]]
        try:
            embs = backend.embed(batch)
            if len(embs) != len(batch):
                raise ValueError("embedder returned the wrong number of vectors")
        except Exception as exc:  # noqa: BLE001
            log.warning("embedding batch failed (%s); using zero vectors for it", exc)
            embs = [[0.0] * backend.dim for _ in batch]
        new_vectors.extend(embs)

    idx = NeuralMemoryIndex(backend.name, backend.model, backend.dim, kept_chunks + new_chunks,
                            kept_vectors + new_vectors, files, str(root), time.time())
    stats = idx.save(vault_path) if save else idx.stats()
    stats.update({"added": added, "updated": updated, "removed": removed, "unchanged": unchanged})
    return stats


def load_index(vault_path: Optional[str | Path] = None) -> Optional[NeuralMemoryIndex]:
    return NeuralMemoryIndex.load(vault_path)


def has_index(vault_path: Optional[str | Path] = None) -> bool:
    return (_index_dir(vault_path) / _MANIFEST).exists()


def index_stats(vault_path: Optional[str | Path] = None) -> Optional[dict[str, Any]]:
    idx = load_index(vault_path)
    return idx.stats() if idx else None


# --------------------------------------------------------------------------- retrieval

def semantic_search(query: str, index: NeuralMemoryIndex, *, backend: Optional[EmbeddingBackend] = None,
                    top_k: int = 10) -> list[dict[str, Any]]:
    """Embed the query with the same backend that built the index and return the nearest chunks.

    If that backend is not available now (model uninstalled, Ollama stopped) the semantic half
    returns nothing rather than comparing vectors from different models; keyword retrieval
    still answers.
    """
    if not query.strip() or not index.vectors:
        return []
    if backend is None:
        if index.backend_name == "deterministic":
            backend = _deterministic_backend(index.dim)
        else:
            backend = select_backend(index.backend_name)
            if (backend.name, backend.dim) != (index.backend_name, index.dim):
                log.warning("index was built with %s (dim %d) but that backend is unavailable; "
                            "semantic half skipped", index.backend_name, index.dim)
                return []
    try:
        qv = backend.embed([query])
    except Exception as exc:  # noqa: BLE001
        log.warning("query embedding failed: %s", exc)
        return []
    return index.search(qv[0], top_k=top_k) if qv else []


def keyword_search(query: str, *, vault_path: Optional[str | Path] = None, limit: int = 15) -> list[dict[str, Any]]:
    """Term-count search: wiki pages count double, title matches add 3 per term."""
    words = list(dict.fromkeys(re.findall(r"\w{3,}", query.lower())))
    if not words:
        return []
    root = _root(vault_path)
    hits: list[dict[str, Any]] = []
    for p in iter_notes(root):
        text = _read(p)
        low = text.lower()
        counts = {w: low.count(w) for w in words}
        matched = [w for w, n in counts.items() if n]
        if not matched:
            continue
        score = float(sum(counts.values()))
        if "10-wiki" in [x.lower() for x in p.relative_to(root).parts]:
            score *= 2
        score += sum(3 for w in words if w in p.stem.lower())
        lines = text.splitlines()
        best, best_n = 0, -1
        for i, line in enumerate(lines):
            n = sum(1 for w in matched if w in line.lower())
            if n > best_n:
                best, best_n = i, n
        lo, hi = max(0, best - 1), min(len(lines), best + 2)
        hits.append({"relative_path": _rel(root, p), "title": _title_of(text, p), "score": score,
                     "matched_terms": matched, "snippet": "\n".join(lines[lo:hi]).strip()[:_SNIPPET_CHARS],
                     "line_start": lo + 1, "line_end": hi, "modified": p.stat().st_mtime})
    hits.sort(key=lambda h: h["score"], reverse=True)
    return hits[:limit]


def _recency(modified: float, now: float) -> float:
    if modified <= 0:
        return 0.0
    age_days = max(0.0, (now - modified) / 86400.0)
    return 0.5 ** (age_days / RECENCY_HALF_LIFE_DAYS)


def _empty_result(query: str, reason: str) -> dict[str, Any]:
    return {"query": query, "results": [], "source_refs": [], "context_text": "", "confidence": "unknown",
            "reason": reason, "semantic_hits": 0, "keyword_hits": 0, "index_available": False}


def hybrid_retrieve(query: str, *, vault_path: Optional[str | Path] = None,
                    index: Optional[NeuralMemoryIndex] = None, backend: Optional[EmbeddingBackend] = None,
                    semantic_k: int = 15, keyword_k: int = 15, top_k: int = 10,
                    semantic_weight: float = SEMANTIC_WEIGHT, keyword_weight: float = KEYWORD_WEIGHT,
                    ) -> dict[str, Any]:
    """Fuse semantic and keyword retrieval.

    Each retriever's scores are normalised to [0, 1] inside its own pool (a keyword score can be
    30 while a cosine never passes 1). Hits are deduped by note keeping the best chunk, then
    ``fused = 0.65*semantic + 0.35*keyword (+0.05 if both found it) + 0.05*recency`` where
    recency halves every 180 days.
    """
    if not query or not query.strip():
        return _empty_result(query, "empty query")
    if index is None:
        index = load_index(vault_path)
    semantic_hits = semantic_search(query, index, backend=backend, top_k=semantic_k) if index and index.vectors else []
    keyword_hits = keyword_search(query, vault_path=vault_path, limit=keyword_k)
    max_k = max((h["score"] for h in keyword_hits), default=1.0) or 1.0

    by_rel: dict[str, dict[str, Any]] = {}

    def entry_for(rel: str, title: str, modified: float) -> dict[str, Any]:
        return by_rel.setdefault(rel, {
            "relative_path": rel, "title": title, "semantic_score": 0.0, "keyword_score": 0.0,
            "matched_terms": [], "snippet": "", "line_start": 0, "line_end": 0,
            "modified": float(modified or 0.0), "source_kinds": []})

    for h in semantic_hits:
        if float(h.get("semantic_score") or 0.0) < SEMANTIC_FLOOR:
            continue
        e = entry_for(h.get("relative_path", ""), h.get("title", ""), h.get("modified", 0.0))
        sem = max(0.0, float(h.get("semantic_score") or 0.0))
        if sem > e["semantic_score"]:
            e.update(semantic_score=sem, snippet=(h.get("text") or "")[:_SNIPPET_CHARS],
                     line_start=int(h.get("line_start") or 0), line_end=int(h.get("line_end") or 0))
        if "semantic" not in e["source_kinds"]:
            e["source_kinds"].append("semantic")
    for h in keyword_hits:
        e = entry_for(h["relative_path"], h["title"], h["modified"])
        kw = float(h["score"]) / max_k
        if kw > e["keyword_score"]:
            e["keyword_score"] = kw
            if not e["snippet"]:
                e.update(snippet=h["snippet"], line_start=h["line_start"], line_end=h["line_end"])
        e["matched_terms"] = list(dict.fromkeys(e["matched_terms"] + h["matched_terms"]))
        if "keyword" not in e["source_kinds"]:
            e["source_kinds"].append("keyword")

    now = time.time()
    fused: list[dict[str, Any]] = []
    for e in by_rel.values():
        score = semantic_weight * e["semantic_score"] + keyword_weight * e["keyword_score"]
        if len(e["source_kinds"]) == 2:
            score += BOTH_BONUS
        score += RECENCY_WEIGHT * _recency(e["modified"], now)
        e["fused_score"] = round(score, 4)
        fused.append(e)
    fused.sort(key=lambda e: (e["fused_score"], e["modified"]), reverse=True)
    top = fused[:top_k]

    if not top:
        confidence, reason = "unknown", "no results"
    else:
        ts = top[0]["fused_score"]
        both = len(top[0]["source_kinds"]) == 2
        confidence = "verified" if ts >= 0.55 and both else "likely" if ts >= 0.35 else "unknown"
        reason = f"top fused_score={ts}"

    ctx = [f"## {r['title']}\n[[{r['relative_path']}]] (lines {r['line_start']}-{r['line_end']}, "
           f"fused={r['fused_score']}, sem={round(r['semantic_score'], 3)}, kw={round(r['keyword_score'], 3)}, "
           f"src={'+'.join(r['source_kinds'])})\n\n{r['snippet']}" for r in top]
    refs = [{"kind": "vault_note", "identifier": f"vault:{r['relative_path']}", "excerpt": r["snippet"][:200],
             "line_start": r["line_start"], "line_end": r["line_end"], "fused_score": r["fused_score"],
             "semantic_score": r["semantic_score"], "keyword_score": r["keyword_score"],
             "source_kinds": list(r["source_kinds"])} for r in top]
    return {"query": query, "results": top, "source_refs": refs, "context_text": "\n\n---\n\n".join(ctx)[:8000],
            "confidence": confidence, "reason": reason, "semantic_hits": len(semantic_hits),
            "keyword_hits": len(keyword_hits), "index_available": bool(index and index.vectors)}


def verify_against_sources(result: dict[str, Any], *, vault_path: Optional[str | Path] = None,
                           min_overlap: int = 24) -> dict[str, Any]:
    """Re-read each hit's note and confirm its snippet is still in the live file.

    Sets ``verified`` on every result and source ref. Confidence drops to "likely" when the top
    hit is not verified (the note was probably edited after it was embedded) and to "unknown"
    when nothing verifies. A path that escapes the vault is never read.
    """
    if not isinstance(result, dict) or not result.get("results"):
        return result
    root = _root(vault_path).resolve()
    any_ok = top_ok = False
    for i, r in enumerate(result["results"]):
        r["verified"] = False
        rel = r.get("relative_path") or ""
        snippet = (r.get("snippet") or "").strip()
        if not rel or not snippet:
            continue
        path = (root / rel).resolve()
        if not path.is_relative_to(root) or not path.is_file() or _SECRET_FILENAME.search(path.name):
            continue
        body = _read(path).lower()
        probe = snippet[:max(min_overlap, 24)].lower()
        ok = probe in body
        if not ok:  # lightly reformatted snippet: fall back to token overlap
            toks = re.findall(r"[A-Za-z0-9_]{3,}", probe)
            ok = bool(toks) and sum(1 for t in toks if t in body) >= max(2, len(toks) // 2)
        r["verified"] = ok
        any_ok = any_ok or ok
        top_ok = top_ok or (ok and i == 0)
    for i, ref in enumerate(result.get("source_refs") or []):
        if i < len(result["results"]):
            ref["verified"] = result["results"][i]["verified"]
    if not any_ok:
        result["confidence"] = "unknown"
        result["reason"] = (result.get("reason") or "") + " (no source verified)"
    elif not top_ok and result.get("confidence") == "verified":
        result["confidence"] = "likely"
        result["reason"] = (result.get("reason") or "") + " (top result not verified)"
    return result


# --------------------------------------------------------------------------- public helpers

def search(query: str, limit: int = 5) -> list[dict[str, Any]]:
    """Hybrid search, source-verified. Returns ``[{path, text, score, verified}]``, best first.

    Works without an index too (then it is keyword retrieval with the same scoring), so callers
    never need to check :func:`has_index` first.
    """
    res = verify_against_sources(hybrid_retrieve(query, top_k=max(1, int(limit))))
    return [{"path": r["relative_path"], "text": r["snippet"], "score": r["fused_score"],
             "verified": bool(r.get("verified"))} for r in res["results"][:max(1, int(limit))]]


def context_for(query: str, limit: int = 3) -> str:
    """Prompt-ready context block: ``### path`` then the best passage, for the top ``limit`` notes."""
    if vault.cloud_blocked():  # memory.send_to_cloud is false and the model is not local
        return ""
    found = search(query, limit=limit)
    if not found:
        return ""
    return "\n\n".join(f"### {h['path']}\n{h['text']}" for h in found)


__all__ = [
    "EmbeddingBackend", "NeuralMemoryIndex", "select_backend", "reset_backend_cache", "deterministic_embed",
    "chunk_text", "chunk_note", "build_index", "load_index", "has_index", "index_stats", "semantic_search",
    "keyword_search", "hybrid_retrieve", "verify_against_sources", "search", "context_for", "looks_like_secret",
]
