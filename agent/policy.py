"""Retrieve one trusted policy passage and verify a local model's recommendation."""

import json
import math
import re
from decimal import Decimal
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from agent.structured import ask_structured

CATALOG = Path(__file__).resolve().parents[1] / "policies" / "refunds.json"
INDEX_PATH = CATALOG.parents[1] / "runs" / "policy-index"
EMBED_MODEL = "all-minilm"
MIN_SIMILARITY = 0.25


class Passage(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    version: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}$")
    topic: Literal["refund-limit", "refund-status", "ticket"]
    text: str = Field(min_length=1)
    limit_minor: int | None = Field(default=None, gt=0)

    @property
    def citation(self):
        return f"{self.version}/{self.topic}"


def load_catalog() -> list[Passage]:
    passages = TypeAdapter(list[Passage]).validate_json(CATALOG.read_bytes())
    if len({p.citation for p in passages}) != len(passages):
        raise ValueError("Duplicate policy passage")
    return passages


def revision(version: str, passages: list[Passage]) -> list[Passage]:
    candidates = [p for p in passages if p.version == version]
    if not candidates:
        raise ValueError("Unknown policy version")
    return candidates


def retrieve_policy(query: str, version: str) -> Passage:
    """Rank only the selected revision by distinct matching keywords."""
    candidates = revision(version, load_catalog())

    def words(text):
        # The order identifier supplies transaction context, not a policy topic.
        return set(re.findall(r"[a-z]+", text.lower())) - {"a", "the", "for", "is", "or", "an", "order"}

    terms = words(query)
    scores = [len(terms & words(p.text)) for p in candidates]
    best = max(scores, default=0)
    if not best or scores.count(best) != 1:
        raise ValueError("No unique policy match")
    return candidates[scores.index(best)]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        raise ValueError("Mismatched dimensions")
    denominator = math.hypot(*a) * math.hypot(*b)
    if not denominator or not math.isfinite(denominator):
        raise ValueError("Invalid vector length")
    return math.sumprod(a, b) / denominator


class Embeddings(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    embeddings: list[list[float]]


async def embed(texts: list[str]) -> list[list[float]]:
    async with httpx.AsyncClient(timeout=45, trust_env=False) as client:
        response = await client.post("http://127.0.0.1:11434/api/embed", json={
            "model": EMBED_MODEL, "input": texts, "truncate": False,
        })
    response.raise_for_status()
    vectors = Embeddings.model_validate_json(response.content).embeddings
    if len(vectors) != len(texts) or any(len(v) != 384 or not math.hypot(*v) for v in vectors):
        raise ValueError("Unexpected embedding response")
    return vectors


async def retrieve_semantic(query: str, version: str, *, stats=None) -> tuple[Passage, dict[str, float]]:
    from agent.policy_index import search

    passages = load_catalog()
    candidates = revision(version, passages)
    if not query.strip():
        raise ValueError("Empty query")
    scores, changes = await search(INDEX_PATH, passages, query, version, EMBED_MODEL, embed)
    if stats is not None:
        stats.update(changes)
    if set(scores) != {p.citation for p in candidates} or not all(map(math.isfinite, scores.values())):
        raise ValueError("Unexpected policy search results")
    best = max(scores.values())
    winners = [p for p in candidates if math.isclose(scores[p.citation], best)]
    if best < MIN_SIMILARITY or len(winners) != 1:
        raise ValueError("No clear semantic match")
    return winners[0], scores


class Recommendation(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    citation: str
    decision: Literal["allow", "deny"]


async def check_policy(query: str, version: str, amount_minor: int, *, local: bool, semantic=False) -> dict:
    evidence = {"retrieval": "semantic" if semantic else "keyword"}
    try:
        if semantic:
            passage, scores = await retrieve_semantic(query, version, stats=evidence)
            evidence.update(embedding_model=EMBED_MODEL, scores=scores)
        else:
            passage = retrieve_policy(query, version)
    except (OSError, ValueError, httpx.HTTPError):
        return {**evidence, "decision": "unavailable"}
    evidence["passage"] = passage.citation
    if passage.topic != "refund-limit" or passage.limit_minor is None:
        return {**evidence, "decision": "unavailable"}
    limit = passage.limit_minor
    evidence["limit_minor"] = limit
    expected = "allow" if amount_minor <= limit else "deny"
    if local:
        context = {
            "citation": passage.citation,
            "policy": f"{passage.text} Maximum INR {Decimal(limit) / 100:.2f} inclusive.",
            "requested_inr": f"{Decimal(amount_minor) / 100:.2f}",
        }
        try:
            answer = await ask_structured(
                json.dumps(context),
                "Use only the supplied policy. Copy the citation exactly. Choose allow when "
                "the requested INR amount is at or below the maximum, otherwise deny. /no_think",
                Recommendation,
            )
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            return {**evidence, "decision": "unavailable"}
        evidence.update(proposal=answer.decision, citation_matches=answer.citation == passage.citation)
        if not evidence["citation_matches"] or answer.decision != expected:
            return {**evidence, "decision": "unverified"}
    return {**evidence, "decision": expected}
