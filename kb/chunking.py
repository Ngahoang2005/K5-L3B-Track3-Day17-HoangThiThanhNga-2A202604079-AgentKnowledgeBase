"""Part 2a — Chunking.

Two strategies so you can *measure* the difference in the benchmark:

  fixed    - sliding window of N characters (the naive baseline, provided)
  heading  - one chunk per markdown section, prefixed with a breadcrumb
             "Page title > H2 > H3" so a chunk still makes sense out of context (you write it)

Every chunk is a dict:
    {"id": "graph-nexus-features-pdf-export#3", "slug": ..., "title": ..., "section": ...,
     "breadcrumb": "PDF Export > Dependencies", "text": "PDF Export > Dependencies\n\nNone. ..."}
"""
from __future__ import annotations

import re

from .crawl import load_pages

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_FENCE = re.compile(r"^```")


def fixed_chunks(page: dict, size: int = 1200, overlap: int = 200) -> list[dict]:
    """Naive baseline: cut the page body every `size` characters with `overlap`."""
    body = page["markdown"]
    out, start, i = [], 0, 0
    while start < len(body):
        text = body[start:start + size]
        out.append(_chunk(page, i, page["title"], text))
        i += 1
        start += size - overlap
    return out


def heading_chunks(page: dict, max_chars: int = 2000) -> list[dict]:
    """One chunk per section, text prefixed with its breadcrumb.

    Rules:
      * A heading line (`## Foo`) starts a new section. Lines inside ``` code fences are
        never headings (code comments often start with '#').
      * The breadcrumb is the page title followed by the *current* H2/H3/... path, e.g.
        "Combos > Arrangements > Lens". The H1 is the page title, do not repeat it.
      * Skip sections whose body (without the breadcrumb) is empty.
      * If a section is longer than `max_chars`, split it on blank lines into pieces of at
        most ~max_chars, each piece keeping the same breadcrumb.
      * Chunk text = breadcrumb + "\\n\\n" + body. Use _chunk() to build the dict.
    """
    out: list[dict] = []
    path: list[tuple[int, str]] = []          # [(level, text), ...] — stack of current headings
    body_lines: list[str] = []
    in_code = False
    title = page["title"]
    counter = 0

    def flush() -> None:
        nonlocal counter
        body = "\n".join(body_lines).strip()
        body_lines.clear()
        if not body:
            return
        crumb = " > ".join([title] + [t for _, t in path])
        if len(body) <= max_chars:
            out.append(_chunk(page, counter, crumb, crumb + "\n\n" + body))
            counter += 1
        else:
            for piece in _split_long(body, max_chars):
                out.append(_chunk(page, counter, crumb, crumb + "\n\n" + piece))
                counter += 1

    for line in page["markdown"].split("\n"):
        if _FENCE.match(line):
            in_code = not in_code
            body_lines.append(line)
            continue
        if not in_code:
            m = _HEADING.match(line)
            if m:
                level = len(m.group(1))
                text = m.group(2).strip()
                if level == 1:                # H1 = page title, never in breadcrumb
                    flush()
                    continue
                flush()
                # drop headings at this level or deeper, then push the new one
                path[:] = [(lv, t) for lv, t in path if lv < level]
                path.append((level, text))
                continue
        body_lines.append(line)
    flush()
    return out


def _split_long(body: str, max_chars: int) -> list[str]:
    """Split a long section body on blank lines into pieces of ~max_chars each."""
    paragraphs = re.split(r"\n\s*\n", body)
    pieces: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for p in paragraphs:
        p_len = len(p)
        if cur and cur_len + p_len + 2 > max_chars:
            pieces.append("\n\n".join(cur))
            cur = [p]
            cur_len = p_len
        else:
            if cur:
                cur_len += 2
            cur.append(p)
            cur_len += p_len
    if cur:
        pieces.append("\n\n".join(cur))
    return pieces
def _chunk(page: dict, i: int, breadcrumb: str, text: str) -> dict:
    return {"id": f"{page['slug']}#{i}", "slug": page["slug"], "title": page["title"],
            "section": page.get("section", ""), "breadcrumb": breadcrumb, "text": text}


def build_chunks(strategy: str = "heading", pages: list[dict] | None = None) -> list[dict]:
    pages = pages if pages is not None else load_pages()
    fn = heading_chunks if strategy == "heading" else fixed_chunks
    return [c for p in pages for c in fn(p)]


if __name__ == "__main__":
    for strategy in ("fixed", "heading"):
        chunks = build_chunks(strategy)
        sizes = sorted(len(c["text"]) for c in chunks)
        print(f"{strategy:8s} {len(chunks):5d} chunks, median {sizes[len(sizes) // 2]} chars, max {sizes[-1]}")
    sample = [c for c in build_chunks("heading") if c["slug"].endswith("pdf-export")][:3]
    for c in sample:
        print("\n---", c["id"], "|", c["breadcrumb"], "\n", c["text"][:300])
