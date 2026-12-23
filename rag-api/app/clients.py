"""Thin async clients for the three upstream services.

- TEI (Hugging Face text-embeddings-inference): POST /embed
- Qdrant: REST API
- LLM: any OpenAI-compatible endpoint (LiteLLM gateway in front of llama.cpp today, vLLM on GPU later)
"""
import uuid

import httpx

from .config import Settings


class Upstreams:
    def __init__(self, settings: Settings, http: httpx.AsyncClient):
        self.s = settings
        self.http = http

    async def embed(self, texts: list[str]) -> list[list[float]]:
        # TEI rejects requests with more inputs than its max client batch size (32 by default).
        out: list[list[float]] = []
        for i in range(0, len(texts), self.s.embed_batch):
            r = await self.http.post(f"{self.s.embed_url}/embed",
                                     json={"inputs": texts[i:i + self.s.embed_batch], "truncate": True})
            r.raise_for_status()
            out.extend(r.json())
        return out

    async def ensure_collection(self, dim: int) -> None:
        url = f"{self.s.qdrant_url}/collections/{self.s.collection}"
        r = await self.http.get(url)
        if r.status_code == 200:
            return
        r = await self.http.put(url, json={"vectors": {"size": dim, "distance": "Cosine"}})
        r.raise_for_status()

    async def upsert(self, vectors: list[list[float]], payloads: list[dict]) -> None:
        points = [
            {"id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{p['source']}#{p['chunk']}")), "vector": v, "payload": p}
            for v, p in zip(vectors, payloads)
        ]
        r = await self.http.put(f"{self.s.qdrant_url}/collections/{self.s.collection}/points?wait=true", json={"points": points})
        r.raise_for_status()

    async def search(self, vector: list[float], k: int) -> list[dict]:
        r = await self.http.post(
            f"{self.s.qdrant_url}/collections/{self.s.collection}/points/search",
            json={"vector": vector, "limit": k, "with_payload": True},
        )
        if r.status_code == 404:  # nothing ingested yet
            return []
        r.raise_for_status()
        return r.json().get("result", [])

    async def chat(self, messages: list[dict]) -> dict:
        headers = {"Authorization": f"Bearer {self.s.llm_api_key}"} if self.s.llm_api_key else {}
        r = await self.http.post(
            f"{self.s.llm_base_url}/chat/completions",
            headers=headers,
            json={"model": self.s.llm_model, "messages": messages, "max_tokens": self.s.max_tokens, "temperature": 0.1},
        )
        r.raise_for_status()
        return r.json()
