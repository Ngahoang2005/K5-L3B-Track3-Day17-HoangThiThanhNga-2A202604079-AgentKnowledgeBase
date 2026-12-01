"""Part 6 — GraphRAG: answer by walking the knowledge graph, not by ranking chunks.

    seeds     entities/symbols named in the question  +  pages BM25 likes best
    expand    breadth-first walk up to `hops`, skipping structural edges and hub nodes
    textualize  typed facts  "head -[REL]-> tail  (source; evidence)"  + best chunk per reached page

Global/community summaries (Edge et al., 2024) are a stretch goal; this is the *local* variant.

    python -m kb.graph_rag "Can I use the 3D view together with map mode?"
    python -m kb.graph_rag --related "map mode"
"""
from __future__ import annotations

import argparse
import re
from collections import deque
from functools import lru_cache

from . import llm
from .flat_rag import generate
from .graph_build import ENTITY_TYPES, canon, load
from .retriever import get_retriever, tokenize

SKIP_RELATIONS = {"IN_SECTION", "NEXT", "MEMBER_OF"}   # structural: they connect everything to everything
HUB_DEGREE = 40                                        # do not expand *through* nodes busier than this
MAX_FACTS = 40
MAX_PAGES = 6


@lru_cache(maxsize=1)
def graph():
    return load()


def _label(g, n: str) -> str:
    return g.nodes[n].get("label", n)


def seeds(question: str, g=None, k_pages: int = 3) -> list[str]:
    """Seed nodes: entity/symbol labels matched in the question, then BM25 page seeds."""
    g = g or graph()
    q = canon(question)

    # ---------- 1) label match (longest first) ----------
    candidates: list[tuple[int, str]] = []
    for n, d in g.nodes(data=True):
        ntype = d.get("type", "")
        # chỉ Symbol + Entity (không lấy Page / Section / Object)
        if ntype not in ENTITY_TYPES and ntype != "Symbol":
            continue
        label = d.get("label", "")
        key = canon(label)
        if not key:
            continue
        if " " in key:
            # multi-word: substring (đã canon → lowercase, 1 space)
            if key in q:
                candidates.append((len(key), n))
        else:
            # single token: whole-word, >= 4 chars để tránh nhiễu
            if len(key) >= 4 and re.search(
                r"(?<![a-z0-9])" + re.escape(key) + r"(?![a-z0-9])", q
            ):
                candidates.append((len(key), n))

    candidates.sort(key=lambda t: -t[0])          # dài trước, ngắn sau

    seen: set[str] = set()
    out: list[str] = []
    for _, n in candidates:
        if n not in seen:
            seen.add(n)
            out.append(n)

    # ---------- 2) BM25 page seeds ----------
    try:
        chunks = get_retriever().search(question, k_pages)
    except Exception:
        chunks = []
    for c in chunks:
        pid = f"page:{c['slug']}"
        if pid in g and pid not in seen:
            seen.add(pid)
            out.append(pid)

    return out
def expand(g, start: list[str], hops: int = 2) -> tuple[set[str], list[tuple]]:
    """BFS over in+out edges, skipping structural edges and hub expansion."""
    start_set = set(start)
    visited: set[str] = {n for n in start if n in g}
    expanded: set[str] = set()
    edges_out: list[tuple] = []
    edges_keys: set[tuple] = set()
    frontier: deque = deque((n, 0) for n in visited)

    while frontier:
        node, depth = frontier.popleft()
        if node in expanded:
            continue
        expanded.add(node)

        # đủ hops → không mở rộng tiếp
        if depth >= hops:
            continue

        # hub cut-off: bậc > HUB_DEGREE thì dừng, trừ seed
        if node not in start_set and g.degree(node) > HUB_DEGREE:
            continue

        # duyệt CẢ in và out
        for u, v, d in (list(g.out_edges(node, data=True))
                        + list(g.in_edges(node, data=True))):
            if d.get("relation") in SKIP_RELATIONS:
                continue

            # dedupe cạnh (mỗi cạnh chỉ ghi 1 lần)
            key = (u, v, d.get("relation"))
            if key in edges_keys:
                continue
            edges_keys.add(key)
            edges_out.append((u, v, d))

            neighbor = v if u == node else u
            if neighbor not in visited:
                visited.add(neighbor)
                frontier.append((neighbor, depth + 1))

    return visited, edges_out
# --------------------------------------------------------------------------- textualize
def _edge_score(d: dict, question_tokens: set[str], g, u, v) -> float:
    """Prefer semantic (llm) edges and edges whose endpoints share words with the question."""
    words = set(tokenize(_label(g, u) + " " + _label(g, v)))
    return {"llm": 3.0, "derived": 1.0}.get(d.get("layer"), 0.5) + len(words & question_tokens)


def textualize(g, question: str, nodes: set[str],
               edges: list[tuple]) -> tuple[str, list[str]]:
    """Rank facts, keep MAX_FACTS; attach one passage per top MAX_PAGES page."""
    q_tokens = set(tokenize(question))
    KEEP_RELATIONS = {"RELATED", "LINKS_TO", "MENTIONS"}

    # ---------- 1) lọc + chấm điểm ----------
    kept = []
    for u, v, d in edges:
        layer = d.get("layer", "")
        rel = d.get("relation", "")
        if layer != "llm" and rel not in KEEP_RELATIONS:
            continue
        kept.append((_edge_score(d, q_tokens, g, u, v), u, v, d))

    kept.sort(key=lambda t: -t[0])
    kept = kept[:MAX_FACTS]

    # ---------- 2) format facts ----------
    lines: list[str] = []
    cite_count: dict[str, int] = {}
    for _score, u, v, d in kept:
        lu, lv = _label(g, u), _label(g, v)
        rel = d.get("relation", "?")
        source = d.get("source", "")
        ev = (d.get("evidence") or "").replace('"', "'").replace("\n", " ")[:200]
        if ev:
            lines.append(f'{lu} -[{rel}]-> {lv}   [{source}] "{ev}"')
        else:
            lines.append(f"{lu} -[{rel}]-> {lv}   [{source}]")

        # đếm số fact nhắc tới mỗi trang (bỏ "derived" — không phải slug)
        if source and source != "derived":
            cite_count[source] = cite_count.get(source, 0) + 1
        for n in (u, v):
            if n.startswith("page:"):
                s = n[len("page:"):]
                cite_count[s] = cite_count.get(s, 0) + 1

    context = "\n".join(lines) if lines else "(no facts in the subgraph)"

    # ---------- 3) top trang + gắn passage ----------
    top_pages = [s for s, _ in
                 sorted(cite_count.items(), key=lambda t: -t[1])[:MAX_PAGES]]

    if top_pages:
        try:
            all_chunks = get_retriever().search(question, 50)
        except Exception:
            all_chunks = []
        by_slug: dict[str, dict] = {}
        for c in all_chunks:
            by_slug.setdefault(c["slug"], c)      # giữ chunk hạng cao nhất mỗi slug

        passages: list[str] = []
        for slug in top_pages:
            c = by_slug.get(slug)
            if c:
                passages.append(f"[{slug}] {c['text']}")
        if passages:
            context += "\n\n---\nPassages:\n\n" + "\n\n".join(passages)

    return context, top_pages

# --------------------------------------------------------------------------- answer
def answer(question: str, hops: int = 2, hybrid: bool = False) -> dict:
    """GraphRAG answer. hybrid=True also appends the flat-RAG top-4 chunks (graph + text)."""
    g = graph()
    start = seeds(question, g)
    nodes, edges = expand(g, start, hops)
    context, pages = textualize(g, question, nodes, edges)
    if hybrid:
        extra = [c for c in get_retriever().search(question, 4) if c["slug"] not in pages]
        context += "\n\n" + "\n\n".join(f"[{c['slug']}] {c['text']}" for c in extra)
        pages += list(dict.fromkeys(c["slug"] for c in extra))
    return {"answer": generate(question, context), "pages": pages, "seeds": start[:10],
            "subgraph": {"nodes": len(nodes), "edges": len(edges)},
            "context_tokens": llm.approx_tokens(context)}


def related(entity: str, g=None) -> list[str]:
    """Every semantic (llm-layer) edge touching an entity, for exploration in class."""
    g = g or graph()
    key = canon(entity)
    nodes = [n for n, d in g.nodes(data=True) if canon(d.get("label", "")) == key]
    out = []
    for n in nodes:
        for u, v, d in list(g.out_edges(n, data=True)) + list(g.in_edges(n, data=True)):
            if d.get("layer") == "llm":
                out.append(f"{_label(g, u)} -[{d['relation']}]-> {_label(g, v)}  [{d['source']}]")
    return sorted(set(out))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="*")
    ap.add_argument("--related")
    ap.add_argument("--hybrid", action="store_true")
    args = ap.parse_args()
    if args.related:
        print("\n".join(related(args.related)) or "(no semantic edges: did you build with the LLM layer?)")
    else:
        q = " ".join(args.question) or "Can I use the 3D view together with map mode?"
        out = answer(q, hybrid=args.hybrid)
        print(out["answer"], "\n\npages:", ", ".join(out["pages"]))
        print("seeds:", out["seeds"], "| subgraph:", out["subgraph"])
