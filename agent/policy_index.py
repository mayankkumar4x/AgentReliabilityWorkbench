"""Local Chroma index for the trusted catalog. Never store customer requests."""

import chromadb
from chromadb.config import Settings


async def search(path, passages, query, version, model, embed):
    # The catalog is small. Reconcile it on each call so edits need no rebuild command.
    try:
        client = chromadb.PersistentClient(path=str(path), settings=Settings(anonymized_telemetry=False))
        try:
            collection = client.get_or_create_collection(
                "refund_policies", embedding_function=None, configuration={"hnsw": {"space": "cosine"}},
            )
            return await _sync_and_search(collection, passages, query, version, model, embed)
        finally:
            client.close()
    except Exception as exc:
        # A storage failure must never bypass the policy check.
        raise ValueError("Policy index unavailable") from exc


async def _sync_and_search(collection, passages, query, version, model, embed):
    stored = collection.get(include=["documents", "metadatas"])
    existing = dict(zip(stored["ids"], zip(stored["documents"], stored["metadatas"], strict=True),
                        strict=True))
    metadata = {p.citation: {"version": p.version, "model": model} for p in passages}
    changed = [p for p in passages if existing.get(p.citation) != (p.text, metadata[p.citation])]
    removed = sorted(existing.keys() - metadata.keys())

    # Identical text across revisions needs one embedding, but distinct searchable IDs.
    texts = list(dict.fromkeys(p.text for p in changed))
    query_vector, *vectors = await embed([query, *texts])
    if changed:
        by_text = dict(zip(texts, vectors, strict=True))
        collection.upsert(
            ids=[p.citation for p in changed],
            documents=[p.text for p in changed],
            embeddings=[by_text[p.text] for p in changed],
            metadatas=[metadata[p.citation] for p in changed],
        )
    if removed:
        collection.delete(ids=removed)

    count = sum(p.version == version for p in passages)
    result = collection.query(query_embeddings=[query_vector], where={"version": version},
                              n_results=count, include=["distances", "documents"])
    documents = {p.citation: p.text for p in passages if p.version == version}
    scores = {}
    for key, text, distance in zip(result["ids"][0], result["documents"][0],
                                   result["distances"][0], strict=True):
        if documents.get(key) != text:
            raise ValueError("Stale passage")
        scores[key] = 1.0 - distance
    return scores, {"documents_embedded": len(texts), "records_updated": len(changed),
                    "records_removed": len(removed)}
