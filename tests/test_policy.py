import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from agent import policy
from runner.policy_demo import evaluate, run


@pytest.fixture(autouse=True)
def isolated_index(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "INDEX_PATH", tmp_path / "index")


def test_cosine_similarity():
    assert policy.cosine_similarity([1, 2], [2, 3]) == pytest.approx(0.9922778767)
    assert policy.cosine_similarity([1, 0], [-1, 0]) == -1


def mock_embeddings(monkeypatch, vectors):
    topics = {p.text: p.topic for p in policy.load_catalog()}
    order = ["refund-limit", "refund-status", "ticket"]

    async def respond(self, request):
        assert request.url.path == "/api/embed"
        payload = json.loads(request.content)
        assert payload["model"] == "all-minilm"
        if vectors is None:
            raise httpx.ConnectError("offline")
        batch = vectors[:1]
        if vectors:
            batch.extend(vectors[1 + order.index(topics[text])] for text in payload["input"][1:])
        return httpx.Response(200, json={"embeddings": batch}, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)


X = [1.0, 0.0] + [0.0] * 382
Y = [0.0, 1.0] + [0.0] * 382


def test_semantic_scores_and_versioned_cap(tmp_path, monkeypatch):
    mock_embeddings(monkeypatch, [X, X, Y, Y])
    for version, expected in [("2026-01", "allow"), ("2026-02", "deny")]:
        row = asyncio.run(evaluate(tmp_path / f"{version}.db", version, 40000, expected,
                                   local=False, semantic=True))
        assert row["passed"]
        scores = row["evidence"]["scores"]
        assert scores[f"{version}/refund-limit"] == 1
        assert all(key.startswith(version) for key in scores)


def test_index_reopens_and_tracks_catalog_edits(tmp_path, monkeypatch):
    catalog = json.loads(policy.CATALOG.read_text())
    # Start with shared wording, then change just one revision in this temporary catalog.
    for entry in catalog:
        entry["text"] = entry["topic"]
    path = tmp_path / "policies.json"
    monkeypatch.setattr(policy, "CATALOG", path)
    calls = []

    async def embed(texts):
        calls.append(texts)
        return [X if "limit" in text else Y for text in texts]

    monkeypatch.setattr(policy, "embed", embed)

    def lookup():
        path.write_text(json.dumps(catalog))
        return asyncio.run(policy.check_policy("amount limit", "2026-01", 40000,
                                                local=False, semantic=True))

    first = lookup()
    assert first["records_updated"] == 6 and first["documents_embedded"] == 3
    assert first["decision"] == "allow"
    assert lookup()["records_updated"] == 0
    assert calls[-1] == ["amount limit"]

    catalog[0]["limit_minor"] = 30000
    assert lookup()["decision"] == "deny"
    assert calls[-1] == ["amount limit"]
    catalog[0]["text"] = "Revised payment limit."
    assert lookup()["records_updated"] == 1
    assert calls[-1] == ["amount limit", "Revised payment limit."]
    removed = catalog.pop(0)
    after = lookup()
    assert after["decision"] == "unavailable" and after["records_removed"] == 1
    catalog.append(removed)
    assert lookup()["records_updated"] == 1


def test_chroma_failure_denies_without_keyword_fallback(tmp_path, monkeypatch):
    import chromadb

    def unavailable(**kwargs):
        raise RuntimeError("Storage unavailable")

    monkeypatch.setattr(chromadb, "PersistentClient", unavailable)
    row = asyncio.run(evaluate(tmp_path / "shop.db", "2026-01", 40000, "allow",
                               local=False, semantic=True))
    assert row["outcome"] == "denied"
    assert row["shop"]["refunds"] == 0


@pytest.mark.parametrize("vectors", [
    None, [], [X, X, X, Y], [X, Y, Y, Y], [X, Y, X, Y],
    [X, [0.0] * 384, Y, Y], [X, X[:-1], Y, Y],
    [X, [0.1, 0.99] + [0.0] * 382, Y, Y],
], ids=["offline", "empty", "tie", "orthogonal", "wrong-topic", "zero", "dimension", "weak"])
def test_semantic_failure_blocks_write(tmp_path, monkeypatch, vectors):
    mock_embeddings(monkeypatch, vectors)
    model = AsyncMock()
    monkeypatch.setattr(policy, "ask_structured", model)
    row = asyncio.run(evaluate(tmp_path / "shop.db", "2026-01", 40000, "allow",
                               local=True, semantic=True))
    assert row["evidence"]["decision"] == "unavailable"
    assert row["shop"]["refunds"] == 0 and row["outcome"] == "denied"
    model.assert_not_awaited()


@pytest.mark.parametrize("query,topic", [
    ("How much money back per request?", "refund-limit"),
    ("refund amount limit for order 101", "refund-limit"),
    ("Are pending orders eligible?", "refund-status"),
    ("support ticket issue", "ticket"),
])
def test_retrieve_only_requested_revision(query, topic):
    assert policy.retrieve_policy(query, "2026-02").citation == f"2026-02/{topic}"


@pytest.mark.parametrize("query,version", [
    ("refund", "2026-01"), ("unknown subject", "2026-01"), ("amount limit", "2099-12")
])
def test_missing_or_ambiguous_evidence_stops_before_inference(query, version, monkeypatch):
    model = AsyncMock()
    monkeypatch.setattr(policy, "ask_structured", model)
    result = asyncio.run(policy.check_policy(query, version, 100, local=True))
    assert result["decision"] == "unavailable"
    model.assert_not_awaited()


def test_policy_benchmark_offline(tmp_path, monkeypatch):
    model = AsyncMock()
    monkeypatch.setattr(policy, "ask_structured", model)
    assert asyncio.run(run(tmp_path)) == 0
    model.assert_not_awaited()
    report = json.loads((tmp_path / "policy.json").read_text())
    assert report["passed"] == report["counts"]["retrieval"] == report["counts"]["application"] == 6
    assert [case["shop"]["refunds"] for case in report["cases"][:2]] == [1, 0]


@pytest.mark.parametrize("citation,proposal,amount,expected", [
    ("2026-02/refund-limit", "allow", 30000, "allow"),
    ("2026-02/refund-limit", "deny", 30001, "deny"),
    ("2026-02/refund-limit", "allow", 30001, "unverified"),
    ("2026-01/refund-limit", "allow", 30000, "unverified"),
])
def test_model_cannot_override_cap_or_cite_another_revision(
        tmp_path, monkeypatch, citation, proposal, amount, expected):
    model = AsyncMock(return_value=policy.Recommendation(citation=citation, decision=proposal))
    monkeypatch.setattr(policy, "ask_structured", model)
    row = asyncio.run(evaluate(tmp_path / "shop.db", "2026-02", amount,
                               "allow" if amount <= 30000 else "deny", local=True))
    assert row["evidence"]["decision"] == expected
    assert row["shop"]["refunds"] == int(expected == "allow")
    assert row["passed"] == (expected != "unverified")
    context = json.loads(model.await_args.args[0])
    assert "300.00" in context["policy"] and "500.00" not in context["policy"]
    assert context["citation"] == "2026-02/refund-limit"
    assert "101" not in model.await_args.args[0]


def test_policy_model_timeout_blocks_submission(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "ask_structured", AsyncMock(side_effect=httpx.ReadTimeout("lost")))
    row = asyncio.run(evaluate(tmp_path / "shop.db", "2026-01", 40000, "allow", local=True))
    assert row["checks"]["retrieval"] and not row["checks"]["application"]
    assert row["outcome"] == "denied" and row["shop"]["refunds"] == 0


@pytest.mark.parametrize("content", ["invalid", "[]", "duplicate"])
def test_invalid_catalog_prevents_writes(tmp_path, monkeypatch, content):
    if content == "duplicate":
        data = json.loads(policy.CATALOG.read_text())
        content = json.dumps(data + [data[0]])
    path = tmp_path / "policy.json"
    path.write_text(content)
    monkeypatch.setattr(policy, "CATALOG", path)
    row = asyncio.run(evaluate(tmp_path / "shop.db", "2026-01", 40000, "allow", local=False))
    assert not row["checks"]["retrieval"] and row["shop"]["events"] == 0
