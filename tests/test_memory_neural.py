"""Hybrid RAG neural memory. Offline: hash embedding, demo mode, temp NYMRAX_HOME."""
from __future__ import annotations

import os
import time

import pytest

from nymrax import config
from nymrax.memory import neural, vault


@pytest.fixture(autouse=True)
def demo_home(tmp_path, monkeypatch):
    monkeypatch.setenv("NYMRAX_HOME", str(tmp_path))
    monkeypatch.setenv("NYMRAX_DEMO", "1")
    monkeypatch.delenv("NYMRAX_EMBED_BACKEND", raising=False)
    config.load(reload=True)
    neural.reset_backend_cache()
    yield
    config.load(reload=True)


def _note(rel: str, text: str) -> None:
    vault.write(rel, text)


def _seed() -> None:
    _note("10-Wiki/Gardening.md", "# Gardening\n\nTomato plants need full sun and regular watering. Compost helps soil.\n")
    _note("01-Projects/Taxes/PROJECT.md", "# Taxes\n\nQuarterly estimated payments are due in April. Keep receipts.\n")
    _note("00-Inbox/random.md", "# Random\n\nBuy milk and call the plumber about the kitchen sink.\n")


def test_demo_selects_deterministic_backend():
    b = neural.select_backend()
    assert (b.name, b.dim) == ("deterministic", 256)
    v = b.embed(["hello world"])[0]
    assert len(v) == 256 and abs(sum(x * x for x in v) - 1.0) < 1e-6
    assert b.embed(["hello world"])[0] == v  # reproducible


def test_chunking_size_and_overlap():
    text = "\n".join(f"line {i} " + "word " * 20 for i in range(60))
    chunks = neural.chunk_text(text)
    assert len(chunks) > 3
    assert all(len(c["text"]) <= 800 + 120 + 200 for c in chunks)
    assert chunks[1]["text"].startswith(chunks[0]["text"][-120:])  # 120-char overlap carried forward
    assert chunks[0]["line_start"] == 1
    assert neural.chunk_text("") == []


def test_build_search_and_index_location():
    _seed()
    stats = neural.build_index()
    assert stats["notes"] == 3 and stats["chunks"] >= 3 and stats["backend"] == "deterministic"
    idx_dir = vault.root() / "07-Agent-Memory" / "Neural-Memory"
    assert (idx_dir / "neural_vectors.npy").exists() and (idx_dir / "neural_index.json").exists()
    hits = neural.search("tomato watering sun", limit=3)
    assert hits and hits[0]["path"] == "10-Wiki/Gardening.md"
    assert set(hits[0]) >= {"path", "text", "score"} and hits[0]["verified"] is True
    assert "Gardening.md" in neural.context_for("tomato watering", limit=1)
    # index artifacts are never indexed back into themselves
    assert all("Neural-Memory" not in h["path"] for h in neural.search("neural index", limit=10))


def test_search_works_without_index_as_keyword():
    _seed()
    assert not neural.has_index()
    assert neural.search("plumber kitchen sink", limit=2)[0]["path"] == "00-Inbox/random.md"


def test_incremental_reindex_by_mtime():
    _seed()
    neural.build_index()
    again = neural.build_index()
    assert (again["added"], again["updated"], again["removed"], again["unchanged"]) == (0, 0, 0, 3)
    p = vault.root() / "00-Inbox" / "random.md"
    p.write_text("# Random\n\nNow about bicycles and tyre pressure.\n", encoding="utf-8")
    os.utime(p, (time.time() + 10, time.time() + 10))
    _note("00-Inbox/new.md", "# New\n\nFresh note about kayaking.\n")
    (vault.root() / "01-Projects" / "Taxes" / "PROJECT.md").unlink()
    third = neural.build_index()
    assert (third["added"], third["updated"], third["removed"], third["unchanged"]) == (1, 1, 1, 1)
    assert neural.search("bicycles tyre", limit=1)[0]["path"] == "00-Inbox/random.md"
    assert not any(h["path"].endswith("PROJECT.md") for h in neural.search("quarterly estimated payments", limit=5))


def test_secrets_are_never_embedded():
    _note("00-Inbox/ok.md", "# Ok\n\nA normal note about deployment checklists.\n")
    secret_line = "config token = 'abcdefghijklmnopqrstuvwxyz123456'"
    mixed = vault.root() / "00-Inbox" / "mixed.md"  # written directly: vault.write itself refuses secrets
    mixed.write_text("# Mixed\n\n" + "Harmless text about routers. " * 40 + "\n\n" + secret_line + "\n", encoding="utf-8")
    (vault.root() / "00-Inbox" / "credentials.md").write_text("# creds\n\nhello world\n", encoding="utf-8")
    neural.build_index()
    idx = neural.load_index()
    blob = "\n".join(c["text"] for c in idx.chunks)
    assert "abcdefghijklmnopqrstuvwxyz123456" not in blob
    assert "credentials.md" not in idx.files
    assert neural.looks_like_secret("key sk-abcdefghijklmnopqrstuv")  # gitleaks:allow


def test_verify_against_sources_flags_edited_notes():
    _seed()
    neural.build_index()
    res = neural.verify_against_sources(neural.hybrid_retrieve("tomato plants sun"))
    assert res["results"][0]["verified"] is True
    (vault.root() / "10-Wiki" / "Gardening.md").write_text("# Gardening\n\nCompletely different now.\n", encoding="utf-8")
    res = neural.verify_against_sources(neural.hybrid_retrieve("tomato plants sun"))
    top = res["results"][0]
    assert top["verified"] is False and res["confidence"] == "unknown"


def test_verify_refuses_paths_outside_vault():
    res = {"results": [{"relative_path": "../../etc/passwd", "snippet": "root:x:0:0"}], "source_refs": [],
           "confidence": "verified", "reason": ""}
    out = neural.verify_against_sources(res)
    assert out["results"][0]["verified"] is False and out["confidence"] == "unknown"


def test_backend_change_forces_full_rebuild():
    _seed()
    neural.build_index()
    other = neural.EmbeddingBackend("deterministic", "sha1-bow-64", 64,
                                    lambda ts: neural.deterministic_embed(ts, dim=64))
    stats = neural.build_index(backend=other)
    assert stats["dim"] == 64 and stats["added"] == 3 and stats["unchanged"] == 0
    assert neural.search("tomato", limit=1)[0]["path"] == "10-Wiki/Gardening.md"
