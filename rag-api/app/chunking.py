"""Chunking strategies.

chunk_text:     fixed word windows with overlap (baseline, used for plain text).
chunk_markdown: split on headings, keep tables / lists / code blocks whole, and prefix every chunk
                with "source > heading path" so the model knows where the text came from.
"""
import re

HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


def chunk_text(text: str, size: int = 180, overlap: int = 30) -> list[str]:
    if size <= 0:
        raise ValueError("size must be positive")
    if not 0 <= overlap < size:
        raise ValueError("overlap must be >= 0 and smaller than size")
    words = text.split()
    if not words:
        return []
    step = size - overlap
    chunks = []
    for start in range(0, len(words), step):
        chunks.append(" ".join(words[start:start + size]))
        if start + size >= len(words):
            break
    return chunks


def _blocks(lines: list[str]) -> list[str]:
    """Group lines into blocks separated by blank lines; a fenced code block is always one block."""
    blocks, cur, in_fence = [], [], False
    for line in lines:
        if line.strip().startswith("```"):
            in_fence = not in_fence
            cur.append(line)
            continue
        if not line.strip() and not in_fence:
            if cur:
                blocks.append("\n".join(cur))
                cur = []
            continue
        cur.append(line)
    if cur:
        blocks.append("\n".join(cur))
    return blocks


TABLE_ROW_SPLIT = 4  # tables with more data rows than this are also indexed one row at a time


def _is_table(block: str) -> bool:
    lines = block.splitlines()
    return len(lines) >= 3 and all(l.lstrip().startswith("|") for l in lines) and set(lines[1].replace("|", "").strip()) <= set("-: ")


def chunk_markdown(text: str, source: str = "", max_words: int = 220) -> list[dict]:
    """Returns [{"heading": "A > B", "text": "<source> > A > B\\n<content>"}]."""
    sections, path, cur = [], [], []

    def flush():
        if any(l.strip() for l in cur):
            sections.append((" > ".join(h for _, h in path), list(cur)))
        cur.clear()

    for line in text.splitlines():
        m = HEADING.match(line)
        if m and not _in_fence(cur):
            flush()
            level, title = len(m.group(1)), m.group(2).strip()
            path[:] = [p for p in path if p[0] < level] + [(level, title)]
        else:
            cur.append(line)
    flush()

    out = []
    for heading, lines in sections:
        prefix = " > ".join(p for p in (source, heading) if p)
        pack, words = [], 0
        for block in _blocks(lines):
            if _is_table(block) and len(block.splitlines()) - 2 > TABLE_ROW_SPLIT:
                # Large table: one chunk per row (with the header), so a single fact is retrievable.
                if pack:
                    out.append(_mk(heading, prefix, pack)); pack, words = [], 0
                rows = block.splitlines()
                for row in rows[2:]:
                    out.append(_mk(heading, prefix, [rows[0] + "\n" + rows[1] + "\n" + row]))
                # Keep the whole table too, for questions that need several rows at once.
                if len(block.split()) <= max_words:
                    out.append(_mk(heading, prefix, [block]))
                continue
            n = len(block.split())
            if n > max_words:  # one huge block: fall back to word windows
                if pack:
                    out.append(_mk(heading, prefix, pack)); pack, words = [], 0
                for piece in chunk_text(block, max_words, max_words // 6):
                    out.append(_mk(heading, prefix, [piece]))
                continue
            if words + n > max_words and pack:
                out.append(_mk(heading, prefix, pack)); pack, words = [], 0
            pack.append(block); words += n
        if pack:
            out.append(_mk(heading, prefix, pack))
    return out


def _in_fence(lines: list[str]) -> bool:
    return sum(1 for l in lines if l.strip().startswith("```")) % 2 == 1


def _mk(heading: str, prefix: str, blocks: list[str]) -> dict:
    body = "\n\n".join(blocks)
    return {"heading": heading, "text": f"{prefix}\n{body}" if prefix else body}
