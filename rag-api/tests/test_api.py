import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

S = Settings(embed_url="http://tei", qdrant_url="http://qdrant", llm_base_url="http://llm/v1", llm_api_key="k")


def client(router: respx.MockRouter) -> TestClient:
    return TestClient(create_app(S, transport=httpx.MockTransport(router.handler)))


@pytest.fixture
def router():
    with respx.mock(assert_all_called=False) as r:
        yield r


def test_health_and_metrics(router):
    with client(router) as c:
        assert c.get("/healthz").json() == {"status": "ok"}
        assert "rag_requests_total" in c.get("/metrics").text


def test_ingest_creates_collection_and_upserts(router):
    router.post("http://tei/embed").mock(return_value=httpx.Response(200, json=[[0.1, 0.2, 0.3]] * 2))
    router.get("http://qdrant/collections/docs").mock(return_value=httpx.Response(404))
    create = router.put("http://qdrant/collections/docs").mock(return_value=httpx.Response(200, json={"result": True}))
    upsert = router.put("http://qdrant/collections/docs/points?wait=true").mock(return_value=httpx.Response(200, json={"result": {}}))
    with client(router) as c:
        r = c.post("/v1/ingest", json={"documents": [{"source": "a.md", "text": "hello world"}, {"source": "b.md", "text": "second doc"}]})
    assert r.status_code == 200 and r.json() == {"documents": 2, "chunks": 2}
    assert create.called and upsert.called


def test_ask_returns_answer_with_sources(router):
    router.post("http://tei/embed").mock(return_value=httpx.Response(200, json=[[0.1, 0.2, 0.3]]))
    router.post("http://qdrant/collections/docs/points/search").mock(return_value=httpx.Response(200, json={"result": [
        {"score": 0.91234, "payload": {"source": "runbook.md", "text": "Restart the pod with kubectl."}}]}))
    llm = router.post("http://llm/v1/chat/completions").mock(return_value=httpx.Response(200, json={
        "choices": [{"message": {"content": "Restart it with kubectl [1]."}}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 8}}))
    with client(router) as c:
        r = c.post("/v1/ask", json={"question": "How do I restart?"})
    body = r.json()
    assert r.status_code == 200
    assert body["answer"].endswith("[1].")
    assert body["sources"] == [{"n": 1, "source": "runbook.md", "score": 0.9123}]
    assert llm.calls.last.request.headers["authorization"] == "Bearer k"


def test_ask_without_documents(router):
    router.post("http://tei/embed").mock(return_value=httpx.Response(200, json=[[0.1]]))
    router.post("http://qdrant/collections/docs/points/search").mock(return_value=httpx.Response(404))
    with client(router) as c:
        r = c.post("/v1/ask", json={"question": "anything?"})
    assert r.status_code == 200 and r.json()["sources"] == []


def test_upstream_failure_is_502(router):
    router.post("http://tei/embed").mock(return_value=httpx.Response(503))
    with client(router) as c:
        r = c.post("/v1/ask", json={"question": "anything?"})
    assert r.status_code == 502


def test_input_validation(router):
    with client(router) as c:
        assert c.post("/v1/ask", json={"question": "x"}).status_code == 422


def test_search_returns_hits_without_llm(router):
    router.post("http://tei/embed").mock(return_value=httpx.Response(200, json=[[0.1, 0.2]]))
    router.post("http://qdrant/collections/docs/points/search").mock(return_value=httpx.Response(200, json={"result": [
        {"score": 0.8, "payload": {"source": "README.md", "heading": "SLOs", "text": "99.5%"}}]}))
    llm = router.post("http://llm/v1/chat/completions")
    with client(router) as c:
        r = c.post("/v1/search", json={"query": "what is the slo?"})
    assert r.status_code == 200
    assert r.json()["hits"][0] == {"source": "README.md", "heading": "SLOs", "score": 0.8, "text": "99.5%"}
    assert not llm.called


def test_embeddings_are_sent_in_batches_of_32(router):
    sizes = []

    def tei(request):
        n = len(__import__("json").loads(request.content)["inputs"])
        sizes.append(n)
        return httpx.Response(413 if n > 32 else 200, json=[[0.1, 0.2]] * n)

    router.post("http://tei/embed").mock(side_effect=tei)
    router.get("http://qdrant/collections/docs").mock(return_value=httpx.Response(200))
    router.put("http://qdrant/collections/docs/points?wait=true").mock(return_value=httpx.Response(200, json={}))
    docs = [{"source": f"d{i}.txt", "text": f"document number {i}"} for i in range(50)]
    with client(router) as c:
        r = c.post("/v1/ingest", json={"documents": docs})
    assert r.status_code == 200 and r.json()["chunks"] == 50
    assert sizes == [32, 18]


def test_search_returns_parent_table_once(router):
    table = "pm.md > Impact\n| Measure | Value |\n|---|---|\n| Duration | 2 h 35 min |\n| Burn | 17x |"
    router.post("http://tei/embed").mock(return_value=httpx.Response(200, json=[[0.1, 0.2]]))
    router.post("http://qdrant/collections/docs/points/search").mock(return_value=httpx.Response(200, json={"result": [
        {"score": 0.9, "payload": {"source": "pm.md", "text": "row: Duration", "parent": table}},
        {"score": 0.8, "payload": {"source": "pm.md", "text": "row: Burn", "parent": table}},
        {"score": 0.7, "payload": {"source": "rb.md", "text": "runbook step 1"}},
    ]}))
    with client(router) as c:
        hits = c.post("/v1/search", json={"query": "how long?", "top_k": 2}).json()["hits"]
    assert [h["text"] for h in hits] == [table, "runbook step 1"]


@pytest.mark.parametrize("bad", ["[1] [2] " + "[3] " * 80, "", "[1]", "the the " * 40])
def test_degenerate_llm_output_is_replaced(router, bad):
    router.post("http://tei/embed").mock(return_value=httpx.Response(200, json=[[0.1, 0.2, 0.3]]))
    router.post("http://qdrant/collections/docs/points/search").mock(return_value=httpx.Response(200, json={"result": [
        {"score": 0.9, "payload": {"source": "runbook.md", "text": "Alloy ships logs to Loki."}}]}))
    router.post("http://llm/v1/chat/completions").mock(return_value=httpx.Response(200, json={
        "choices": [{"message": {"content": bad}}], "usage": {}}))
    with client(router) as c:
        body = c.post("/v1/ask", json={"question": "Which tool collects logs?"}).json()
        assert body["answer"].startswith("I don't know")
        assert "rag_degenerate_answers_total" in c.get("/metrics").text


def test_normal_answer_is_kept(router):
    from app.main import is_degenerate
    assert not is_degenerate("Grafana Alloy collects pod logs and ships them to Loki [1].")
    assert not is_degenerate("It lasted about 2 h 35 min [2].")


def test_metrics_use_route_label_with_bounded_values(router):
    with client(router) as c:
        c.get("/no-such-page")
        c.post("/v1/ask", json={"question": "x"})  # 422: validation error, still counted by route
        text = c.get("/metrics").text
    assert 'rag_requests_total{route="unmatched",status="404"}' in text
    assert 'rag_requests_total{route="/v1/ask",status="422"}' in text
    assert "endpoint=" not in text.split("rag_requests_total", 1)[1].split("# HELP", 1)[0]


def test_unreachable_upstream_fails_fast_with_502(router):
    router.post("http://tei/embed").mock(side_effect=httpx.ConnectTimeout("connect timed out"))
    with client(router) as c:
        r = c.post("/v1/ask", json={"question": "Which tool collects logs?"})
    assert r.status_code == 502


def test_connect_timeout_is_short_and_read_timeout_long(router):
    with client(router) as c:
        t = c.app.state.up.http.timeout
    assert t.connect == 5 and t.read == 60
