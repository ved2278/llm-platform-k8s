import pytest

from app.chunking import chunk_text


def test_empty_text_gives_no_chunks():
    assert chunk_text("   ") == []


def test_short_text_is_one_chunk():
    assert chunk_text("a b c", size=10, overlap=2) == ["a b c"]


def test_chunks_overlap_and_cover_everything():
    words = [f"w{i}" for i in range(25)]
    chunks = chunk_text(" ".join(words), size=10, overlap=3)
    assert chunks[0].split()[-3:] == chunks[1].split()[:3]
    assert chunks[-1].split()[-1] == "w24"


@pytest.mark.parametrize("size,overlap", [(0, 0), (5, 5), (5, -1)])
def test_invalid_arguments(size, overlap):
    with pytest.raises(ValueError):
        chunk_text("a b c", size=size, overlap=overlap)


from app.chunking import chunk_markdown

MD = """# Runbook

## 1. Confirm impact (2 min)
- Grafana dashboard: which window is burning?
- kubectl -n demo get pods

## 2. Costs

| Item | Price |
|---|---|
| Node | 22.67 |
| LB | 3 |

```bash
echo one

echo two
```
"""


def test_markdown_chunks_carry_source_and_heading():
    chunks = chunk_markdown(MD, "runbook.md")
    first = chunks[0]
    assert first["heading"] == "Runbook > 1. Confirm impact (2 min)"
    assert first["text"].startswith("runbook.md > Runbook > 1. Confirm impact (2 min)\n")
    assert "kubectl -n demo get pods" in first["text"]


def test_tables_and_code_blocks_stay_whole():
    costs = [c for c in chunk_markdown(MD, "r.md") if c["heading"].endswith("2. Costs")]
    assert len(costs) == 1
    assert "| Node | 22.67 |" in costs[0]["text"] and "| LB | 3 |" in costs[0]["text"]
    assert "echo one\n\necho two" in costs[0]["text"]


def test_long_sections_split_under_limit():
    text = "# Big\n\n" + "\n\n".join(" ".join(["w"] * 50) for _ in range(10))
    chunks = chunk_markdown(text, "big.md", max_words=120)
    assert len(chunks) >= 4
    assert all(len(c["text"].split()) <= 120 + 5 for c in chunks)


def test_large_tables_are_split_into_rows_with_header():
    md = "# Impact\n\n| Measure | Value |\n|---|---|\n" + "\n".join(f"| m{i} | v{i} |" for i in range(6))
    rows = chunk_markdown(md, "pm.md")
    assert len(rows) == 7  # 6 row chunks + the whole table
    assert rows[3]["text"] == "pm.md > Impact\n| Measure | Value |\n|---|---|\n| m3 | v3 |"
    assert "| m0 | v0 |" in rows[6]["text"] and "| m5 | v5 |" in rows[6]["text"]


def test_small_tables_stay_whole():
    md = "# T\n\n| a | b |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |"
    assert len(chunk_markdown(md, "x.md")) == 1
