"""RAG API: ingest documents, then answer questions grounded in them, with sources."""
import re
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel, Field

from .chunking import chunk_markdown, chunk_text
from .clients import Upstreams
from .config import Settings

SYSTEM_PROMPT = (
    "Answer the question using only the numbered context. "
    "Be specific: copy exact numbers, names, commands and step titles from the context. "
    "Answer in at most 3 sentences. "
    "If the context does not contain the answer, say you don't know. "
    "Cite the context you used as [1], [2]."
)

# Label is "route", not "endpoint": the Prometheus Operator adds its own endpoint=<port> target label,
# which would rename ours to exported_endpoint (postmortem 2026-12-24).
REQUESTS = Counter("rag_requests_total", "API requests", ["route", "status"])
LATENCY = Histogram("rag_request_duration_seconds", "End-to-end request latency", ["route"],
                    buckets=(0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 30, 60))
STAGE = Histogram("rag_stage_duration_seconds", "Latency per pipeline stage", ["stage"],
                  buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 30, 60))
TOKENS = Counter("rag_llm_tokens_total", "Tokens reported by the LLM", ["kind"])
DEGENERATE = Counter("rag_degenerate_answers_total", "LLM outputs replaced because they were empty or looping")
FALLBACK = "I don't know: the model did not produce a usable answer."
CITATION = re.compile(r"\[\d+\]")


def is_degenerate(answer: str) -> bool:
    """True for output with no real words (e.g. only "[3] [3] [3] ...") or a repetition loop."""
    words = CITATION.sub(" ", answer).split()
    if len(words) < 2:
        return True
    tokens = answer.split()
    return len(tokens) >= 30 and len(set(tokens)) / len(tokens) < 0.2


class Document(BaseModel):
    source: str = Field(min_length=1, max_length=300)
    text: str = Field(min_length=1, max_length=200_000)


class IngestRequest(BaseModel):
    documents: list[Document] = Field(min_length=1, max_length=50)


class SearchRequest(BaseModel):
    query: str = Field(min_length=3, max_length=2000)
    top_k: int | None = Field(default=None, ge=1, le=10)


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    top_k: int | None = Field(default=None, ge=1, le=10)


def _route(request: Request) -> str:
    """The matched route template (bounded label values); unknown paths share one value."""
    r = request.scope.get("route")
    return getattr(r, "path", "unmatched")


def create_app(settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Fail fast when an upstream is unreachable (short connect timeout), but give generation time to finish.
        timeout = httpx.Timeout(settings.timeout_s, connect=settings.connect_timeout_s)
        async with httpx.AsyncClient(timeout=timeout, transport=transport) as http:
            app.state.up = Upstreams(settings, http)
            yield

    app = FastAPI(title="rag-api", version="0.1.0", lifespan=lifespan)

    @app.middleware("http")
    async def metrics_mw(request: Request, call_next):
        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            REQUESTS.labels(_route(request), "500").inc()
            raise
        route = _route(request)
        if route not in ("/metrics", "/healthz"):
            REQUESTS.labels(route, str(response.status_code)).inc()
            LATENCY.labels(route).observe(time.perf_counter() - start)
        return response

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/metrics")
    async def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    async def retrieve(up: "Upstreams", qvec: list[float], k: int) -> list[dict]:
        """Search a wider pool, swap table rows for their parent table, drop duplicates, keep k."""
        hits, seen = [], set()
        for h in await up.search(qvec, k * 3):
            text = h["payload"].get("parent") or h["payload"]["text"]
            if text in seen:
                continue
            seen.add(text)
            hits.append({**h, "payload": {**h["payload"], "text": text}})
            if len(hits) == k:
                break
        return hits

    @app.post("/v1/ingest")
    async def ingest(req: IngestRequest, request: Request):
        up: Upstreams = request.app.state.up
        chunks, payloads = [], []
        for doc in req.documents:
            if settings.chunker == "markdown" and doc.source.lower().endswith((".md", ".markdown")):
                pieces = chunk_markdown(doc.text, doc.source, settings.chunk_words)
            else:
                pieces = [{"heading": "", "text": t} for t in chunk_text(doc.text, settings.chunk_words, settings.chunk_overlap)]
            for i, p in enumerate(pieces):
                chunks.append(p["text"])
                payload = {"source": doc.source, "chunk": i, "heading": p["heading"], "text": p["text"]}
                if p.get("parent"):
                    payload["parent"] = p["parent"]
                payloads.append(payload)
        try:
            with STAGE.labels("embed").time():
                vectors = await up.embed(chunks)
            await up.ensure_collection(len(vectors[0]))
            with STAGE.labels("upsert").time():
                await up.upsert(vectors, payloads)
        except httpx.HTTPError as e:
            raise HTTPException(status_code=502, detail=f"upstream error: {type(e).__name__}") from e
        return {"documents": len(req.documents), "chunks": len(chunks)}

    @app.post("/v1/search")
    async def search(req: SearchRequest, request: Request):
        """Retrieval only, no LLM: used by the evaluation and the CI quality gate."""
        up: Upstreams = request.app.state.up
        try:
            with STAGE.labels("embed").time():
                qvec = (await up.embed([req.query]))[0]
            with STAGE.labels("retrieve").time():
                hits = await retrieve(up, qvec, req.top_k or settings.top_k)
        except httpx.HTTPError as e:
            raise HTTPException(status_code=502, detail=f"upstream error: {type(e).__name__}") from e
        return {"hits": [{"source": h["payload"]["source"], "heading": h["payload"].get("heading", ""),
                          "score": round(h.get("score", 0.0), 4), "text": h["payload"]["text"]} for h in hits]}

    @app.post("/v1/ask")
    async def ask(req: AskRequest, request: Request):
        up: Upstreams = request.app.state.up
        k = req.top_k or settings.top_k
        try:
            with STAGE.labels("embed").time():
                qvec = (await up.embed([req.question]))[0]
            with STAGE.labels("retrieve").time():
                hits = await retrieve(up, qvec, k)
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
        answer = out["choices"][0]["message"]["content"] or ""
        if is_degenerate(answer):
            DEGENERATE.inc()
            answer = FALLBACK
        return {
            "answer": answer,
            "sources": [{"n": i + 1, "source": h["payload"]["source"], "score": round(h.get("score", 0.0), 4)} for i, h in enumerate(hits)],
            "usage": usage,
        }

    return app


app = create_app()
