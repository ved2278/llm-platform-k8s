"""RAG API: ingest documents, then answer questions grounded in them, with sources."""
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel, Field

from .chunking import chunk_text
from .clients import Upstreams
from .config import Settings

SYSTEM_PROMPT = (
    "You answer questions using only the provided context. "
    "If the context does not contain the answer, say you don't know. "
    "Cite sources as [1], [2] matching the context numbers."
)

REQUESTS = Counter("rag_requests_total", "API requests", ["endpoint", "status"])
LATENCY = Histogram("rag_request_duration_seconds", "End-to-end request latency", ["endpoint"],
                    buckets=(0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 30, 60))
STAGE = Histogram("rag_stage_duration_seconds", "Latency per pipeline stage", ["stage"],
                  buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 30, 60))
TOKENS = Counter("rag_llm_tokens_total", "Tokens reported by the LLM", ["kind"])


class Document(BaseModel):
    source: str = Field(min_length=1, max_length=300)
    text: str = Field(min_length=1, max_length=200_000)


class IngestRequest(BaseModel):
    documents: list[Document] = Field(min_length=1, max_length=50)


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    top_k: int | None = Field(default=None, ge=1, le=10)


def create_app(settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with httpx.AsyncClient(timeout=settings.timeout_s, transport=transport) as http:
            app.state.up = Upstreams(settings, http)
            yield

    app = FastAPI(title="rag-api", version="0.1.0", lifespan=lifespan)

    @app.middleware("http")
    async def metrics_mw(request: Request, call_next):
        start = time.perf_counter()
        endpoint = request.url.path
        try:
            response = await call_next(request)
        except Exception:
            REQUESTS.labels(endpoint, "500").inc()
            raise
        if endpoint not in ("/metrics", "/healthz"):
            REQUESTS.labels(endpoint, str(response.status_code)).inc()
            LATENCY.labels(endpoint).observe(time.perf_counter() - start)
        return response

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/metrics")
    async def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.post("/v1/ingest")
    async def ingest(req: IngestRequest, request: Request):
        up: Upstreams = request.app.state.up
        chunks, payloads = [], []
        for doc in req.documents:
            for i, c in enumerate(chunk_text(doc.text, settings.chunk_words, settings.chunk_overlap)):
                chunks.append(c)
                payloads.append({"source": doc.source, "chunk": i, "text": c})
        try:
            with STAGE.labels("embed").time():
                vectors = await up.embed(chunks)
            await up.ensure_collection(len(vectors[0]))
            with STAGE.labels("upsert").time():
                await up.upsert(vectors, payloads)
        except httpx.HTTPError as e:
            raise HTTPException(status_code=502, detail=f"upstream error: {type(e).__name__}") from e
        return {"documents": len(req.documents), "chunks": len(chunks)}

    @app.post("/v1/ask")
    async def ask(req: AskRequest, request: Request):
        up: Upstreams = request.app.state.up
        k = req.top_k or settings.top_k
        try:
            with STAGE.labels("embed").time():
                qvec = (await up.embed([req.question]))[0]
            with STAGE.labels("retrieve").time():
                hits = await up.search(qvec, k)
            if not hits:
                return {"answer": "I don't know: no documents have been ingested yet.", "sources": [], "usage": {}}
            context = "\n\n".join(f"[{i + 1}] ({h['payload']['source']}) {h['payload']['text']}" for i, h in enumerate(hits))
            messages = [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"Context:\n{context}\n\nQuestion: {req.question}"},
            ]
            with STAGE.labels("generate").time():
                out = await up.chat(messages)
        except httpx.HTTPError as e:
            raise HTTPException(status_code=502, detail=f"upstream error: {type(e).__name__}") from e
        usage = out.get("usage") or {}
        for kind in ("prompt_tokens", "completion_tokens"):
            if isinstance(usage.get(kind), int):
                TOKENS.labels(kind.split("_")[0]).inc(usage[kind])
        return {
            "answer": out["choices"][0]["message"]["content"],
            "sources": [{"n": i + 1, "source": h["payload"]["source"], "score": round(h.get("score", 0.0), 4)} for i, h in enumerate(hits)],
            "usage": usage,
        }

    return app


app = create_app()
