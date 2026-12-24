from __future__ import annotations

import io

import pytest
from pypdf import PdfWriter
from reportlab.pdfgen import canvas
from sqlalchemy import func, select, text

from app.container import Container
from app.core.errors import InvalidInputError
from app.models import ChunkEmbedding, EmbeddingIndex
from app.rag import service as rag_service
from app.rag.chunking import MAX_TOKENS, chunk, estimate_tokens
from app.rag.embeddings import HashingEmbedder
from app.rag.extract import Page, clean, extract
from tests.conftest import Api


def pdf(*pages: str) -> bytes:
    out = io.BytesIO()
    c = canvas.Canvas(out)
    for number, body in enumerate(pages, 1):
        c.drawString(72, 800, "ACME internal")
        for i, line in enumerate(body.split("\n")):
            c.drawString(72, 760 - 16 * i, line)
        c.drawString(72, 30, f"Page {number} of {len(pages)}")
        c.showPage()
    c.save()
    return out.getvalue()


def test_pdf_text_is_cleaned_and_keeps_page_numbers():
    pages = clean(
        extract("guide.pdf", pdf("First page text", "Second page about con-\nnections", "Third page"))
    )
    assert [p.number for p in pages] == [1, 2, 3]
    joined = " ".join(p.text for p in pages)
    assert "ACME internal" not in joined and "of 3" not in joined
    assert "connections" in joined


def test_bad_files_are_refused():
    encrypted = PdfWriter()
    encrypted.add_blank_page(100, 100)
    encrypted.encrypt("secret")
    buffer = io.BytesIO()
    encrypted.write(buffer)
    blank = PdfWriter()
    blank.add_blank_page(100, 100)
    empty = io.BytesIO()
    blank.write(empty)
    for name, data, message in [
        ("x.exe", b"MZ", "Only PDF"),
        ("x.pdf", b"hello", "not a PDF"),
        ("x.pdf", b"%PDF-1.7 broken", "cannot be read"),
        ("x.txt", b"a\x00b", "not plain text"),
        ("x.pdf", buffer.getvalue(), "password"),
        ("x.pdf", empty.getvalue(), "OCR"),
    ]:
        with pytest.raises(InvalidInputError, match=message):
            extract(name, data)


def test_chunks_follow_headings_and_stay_within_the_model_limit():
    long = " ".join(f"Sentence number {i} explains one more detail of the procedure." for i in range(120))
    source = f"# Guide\n\nIntro.\n\n## Part A\n\n{long}\n\n## Part B\n\nShort.\n\n{'x' * 4000}"
    chunks = chunk([Page(None, source)])
    assert [c.position for c in chunks] == list(range(len(chunks)))
    assert {c.heading for c in chunks} == {"Guide", "Guide > Part A", "Guide > Part B"}
    assert max(c.tokens for c in chunks) <= MAX_TOKENS + 60  # room for the repeated paragraph
    assert sum(estimate_tokens(c.content) for c in chunks) >= estimate_tokens(long)


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("QueuePool limit reached connection timed out", "database-connection-pool-troubleshooting.md"),
        ("signing key not found in cached JWKS", "token-validation-and-signing-keys.md"),
        ("worker queue saturated high CPU add replicas", "high-cpu-and-slow-responses.md"),
        ("how do I roll back a deployment", "deployment-rollback.pdf"),
    ],
)
async def test_search_finds_the_right_document(query, expected, container: Container):
    hits = await container.knowledge.search(query, limit=3)
    assert expected in [h.filename for h in hits]
    top = hits[0]
    assert top.reference.startswith(top.filename)
    assert top.content and top.similarity is not None


async def test_unrelated_queries_return_nothing(container: Container):
    assert await container.knowledge.search("zebra umbrella quantum marmalade") == []


async def test_similarity_is_computed_by_pgvector(container: Container):
    """The number the service reports equals a cosine similarity computed independently."""
    query = "signing key not found in cached JWKS"
    top = max(await container.knowledge.search(query), key=lambda h: h.similarity or 0)
    embedder = HashingEmbedder()
    a = await embedder.query(query)
    b = (await embedder.documents([f"{top.heading}\n{top.content}"]))[0]
    assert top.similarity == pytest.approx(sum(x * y for x, y in zip(a, b, strict=True)), abs=2e-3)
    async with container.db.session() as s:
        names = (await s.scalars(text("SELECT indexdef FROM pg_indexes WHERE indexname LIKE 'hnsw_%'"))).all()
    assert any("hnsw" in n and "vector_cosine_ops" in n for n in names)


async def test_upload_versioning_filters_and_delete(operator: Api, viewer: Api):
    def files(body: bytes) -> dict:
        return {
            "files": {"file": ("../Redis failover.txt", body)},
            "data": {"category": "runbook", "source": "wiki"},
        }

    await viewer.fails(403, "POST", "/knowledge/documents", **files(b"hello there"))
    first = await operator.ok(
        "POST",
        "/knowledge/documents",
        **files(b"REDIS FAILOVER\n\nPromote the replica with the sentinel command."),
    )
    assert (first["filename"], first["version"], first["chunks"]) == ("Redis failover.txt", 1, 1)
    error = await operator.fails(
        409,
        "POST",
        "/knowledge/documents",
        **files(b"REDIS FAILOVER\n\nPromote the replica with the sentinel command."),
    )
    assert error["code"] == "duplicate_document"
    second = await operator.ok(
        "POST",
        "/knowledge/documents",
        **files(b"REDIS FAILOVER\n\nPromote the replica with the orchestrator button."),
    )
    assert second["version"] == 2

    found = (
        await viewer.ok(
            "GET", "/knowledge/search", params={"q": "promote redis replica failover", "category": "runbook"}
        )
    )["items"]
    assert found[0]["filename"] == "Redis failover.txt"
    assert "orchestrator" in found[0]["passage"]
    assert not any("sentinel" in f["passage"] for f in found), "an outdated version was returned"
    other = (
        await viewer.ok(
            "GET", "/knowledge/search", params={"q": "promote redis replica failover", "category": "database"}
        )
    )["items"]
    assert "Redis failover.txt" not in [f["filename"] for f in other]
    by_source = (
        await viewer.ok(
            "GET", "/knowledge/search", params={"q": "promote redis replica failover", "source": "wiki"}
        )
    )["items"]
    assert {f["filename"] for f in by_source} == {"Redis failover.txt"}

    shown = await viewer.ok("GET", f"/knowledge/documents/{second['id']}")
    assert shown["content"][0]["heading"] == "Redis Failover"
    await operator.ok("DELETE", f"/knowledge/documents/{second['id']}")
    await viewer.fails(404, "GET", f"/knowledge/documents/{first['id']}")


async def test_a_new_embedding_model_builds_a_second_generation(container: Container, monkeypatch):
    """Changing the model re-embeds everything next to the old vectors, then switches. Search never mixes the two."""
    before = await container.knowledge.index_status()

    class Smaller(HashingEmbedder):
        model = "opspilot/hashing-small"

    registry = container.knowledge._embedders
    small = Smaller(128)
    monkeypatch.setitem(registry._cache, small.model, small)
    monkeypatch.setattr(type(registry), "current", property(lambda _: small))
    index = await container.knowledge.ensure_index()
    assert (index.model, index.dimension) == (small.model, 128)
    assert (await container.knowledge.search("signing key not found in cached JWKS"))[
        0
    ].filename == "token-validation-and-signing-keys.md"
    async with container.db.session() as s:
        states = dict((await s.execute(select(EmbeddingIndex.model, EmbeddingIndex.status))).tuples().all())
        assert states[small.model] == "active" and list(states.values()).count("active") == 1
        assert (
            await s.scalar(
                select(func.count()).select_from(ChunkEmbedding).where(ChunkEmbedding.index_id == index.id)
            )
            == before["chunks"]
        )
    monkeypatch.undo()
    assert (await container.knowledge.ensure_index()).model == "opspilot/hashing-v1"


async def test_pipeline_version_is_part_of_the_generation(container: Container, monkeypatch):
    monkeypatch.setattr(rag_service, "PIPELINE_VERSION", 99)
    assert (await container.knowledge.ensure_index()).pipeline_version == 99
    monkeypatch.undo()
    assert (await container.knowledge.ensure_index()).pipeline_version == 1
