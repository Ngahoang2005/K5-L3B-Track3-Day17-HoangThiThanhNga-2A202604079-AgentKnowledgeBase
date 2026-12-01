"""Part 5 — Build a knowledge graph in three layers.

  (a) deterministic  free, exact, from crawl metadata (no LLM):
        Page -IN_SECTION-> Section        Page -NEXT-> Page        Page -LINKS_TO-> Page
        Page -MENTIONS-> Symbol           Symbol -MEMBER_OF-> Object (Chart.load -> Chart)
  (b) llm            ontology-constrained triple extraction, one call per page (strong model):
        only ENTITY_TYPES and RELATIONS below are accepted; every triple must carry an evidence
        quote that really occurs in the page (cheap anti-hallucination check)
  (c) derived        computed from (a)+(b): Entity -MENTIONED_IN-> Page, Page -RELATED-> Page
  (stretch) similar  Entity -SIMILAR_TO-> Entity of the same type that co-occur on the same pages

    python -m kb.graph_build --no-llm      # layer (a) only, instant
    python -m kb.graph_build               # all layers (~110 strong calls, cached)

Outputs: out/graph.json (node-link), out/graph.graphml (Gephi/yEd), out/triples.jsonl.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict

import networkx as nx

from . import config, llm
from .crawl import load_pages

ENTITY_TYPES = ["Feature", "Method", "Option", "Event", "Library", "Mode", "Component", "Value"]
RELATIONS = {
    "REQUIRES": "X needs Y to work (dependency, prerequisite, call order)",
    "CONFIGURED_BY": "X is controlled or enabled by option/method Y",
    "DEFAULT_IS": "the default value or behaviour of X is Y",
    "ALTERNATIVE_TO": "Y can be used instead of X",
    "REPLACED_BY": "X was removed or deprecated and Y replaces it",
    "INCOMPATIBLE_WITH": "X does not work together with Y, or is ignored while Y is active",
    "IGNORES": "X does not take Y into account",
    "PART_OF": "X is a sub-feature or component of Y",
}
TRIPLE_FILE = config.OUT / "triples.jsonl"

EXTRACT_SYSTEM = f"""You extract a knowledge graph from one page of the Graph Nexus JavaScript SDK docs.
Allowed entity types: {", ".join(ENTITY_TYPES)}.
Allowed relations (use ONLY these):
{chr(10).join(f"- {r}: {d}" for r, d in RELATIONS.items())}
Reply with a JSON array and nothing else. Each item:
{{"head": "...", "head_type": "...", "relation": "...", "tail": "...", "tail_type": "...",
  "evidence": "<verbatim quote from the page, at most 25 words>"}}
Rules: at most 12 triples, most important first. Use canonical names: API calls as written in the
docs without parentheses (chart.layout, GraphNexus.mode), options by name (selfLinks), features by
their page name (map mode, 3D view, PDF export). Skip anything not stated on the page."""


# -------------------------------------------------------------------- helpers
def canon(name: str) -> str:
    """Normalise an entity name to a node id: 'Chart.layout()' -> 'chart.layout'."""
    name = re.sub(r"[`'\"]", "", name).strip()
    name = re.sub(r"\(.*?\)$", "", name).strip()
    return re.sub(r"\s+", " ", name).lower()


def evidence_ok(evidence: str, page_text: str, min_overlap: float = 0.7) -> bool:
    """True if the quote really comes from the page: exact substring (whitespace/case-insensitive)
    or at least `min_overlap` of its words appear in the page."""
    norm = lambda s: re.sub(r"\s+", " ", s.lower()).strip()
    ev, page = norm(evidence), norm(page_text)
    if len(ev) < 8:
        return False
    if ev in page:
        return True
    words = re.findall(r"[a-z0-9.]+", ev)
    page_words = set(re.findall(r"[a-z0-9.]+", page))
    return bool(words) and sum(w in page_words for w in words) / len(words) >= min_overlap


def deterministic_layer(g: nx.MultiDiGraph, pages: list[dict]) -> None:
    """Add Page, Section, Symbol, Object nodes + 5 deterministic edge types."""
    slugs = {p["slug"] for p in pages}

    for page in pages:
        slug = page["slug"]
        page_id = f"page:{slug}"
        title = page.get("title") or slug
        section = (page.get("section") or "").strip()

        # --- Page node ---
        g.add_node(page_id, type="Page", label=title, title=title, section=section)

        # --- IN_SECTION ---
        if section:
            sec_id = f"section:{section}"
            if sec_id not in g:
                g.add_node(sec_id, type="Section", label=section)
            g.add_edge(page_id, sec_id, relation="IN_SECTION",
                       layer="deterministic", source=slug)

        # --- NEXT (chỉ nếu target có trong pages) ---
        nxt = (page.get("next") or "").strip()
        if nxt and nxt in slugs and nxt != slug:
            g.add_edge(page_id, f"page:{nxt}", relation="NEXT",
                       layer="deterministic", source=slug)

        # --- LINKS_TO (chỉ nếu target có trong pages) ---
        for link in page.get("links") or []:
            link = (link or "").strip()
            if link in slugs and link != slug:
                g.add_edge(page_id, f"page:{link}", relation="LINKS_TO",
                           layer="deterministic", source=slug)

        # --- MENTIONS + MEMBER_OF ---
        for symbol in page.get("symbols") or []:
            symbol = (symbol or "").strip()
            if not symbol:
                continue
            key = canon(symbol)
            if not key:
                continue
            # Keep the API symbol's original casing in graph IDs (e.g. Chart.load).
            sym_id = f"sym:{symbol}"
            if sym_id not in g:
                g.add_node(sym_id, type="Symbol", label=symbol)
            g.add_edge(page_id, sym_id, relation="MENTIONS",
                       layer="deterministic", source=slug)

            # MEMBER_OF: chart.layout -> obj:chart
            if "." in symbol:
                obj_name = symbol.split(".", 1)[0].strip()
                if obj_name:
                    obj_key = canon(obj_name)
                    if obj_key:
                        # Keep object IDs consistent with the original API casing too.
                        obj_id = f"obj:{obj_name}"
                        if obj_id not in g:
                            g.add_node(obj_id, type="Object", label=obj_name)
                        g.add_edge(sym_id, obj_id, relation="MEMBER_OF",
                                   layer="deterministic", source="api")

def extract_triples(page: dict) -> list[dict]:
    """Extract valid triples from one page (strong tier + validation)."""
    body = page["markdown"][:8000]
    user = (
        f"Page: {page['title']}\n"
        f"Slug: {page['slug']}\n"
        f"Section: {page.get('section', '')}\n\n"
        f"{body}"
    )

    try:
        raw = llm.chat(user, system=EXTRACT_SYSTEM, tier="strong")
    except Exception:
        return []

    # --- parse ---
    data = llm.parse_json(raw, default=[])
    if isinstance(data, dict):                   # đôi khi model wrap {"triples": [...]}
        data = data.get("triples") or data.get("items") or []
    if not isinstance(data, list):
        return []

    # --- validate ---
    page_text = page["markdown"]
    valid: list[dict] = []
    for item in data[:12]:                       # tối đa 12, prompt đã dặn
        if not isinstance(item, dict):
            continue

        head = str(item.get("head", "")).strip()
        tail = str(item.get("tail", "")).strip()
        rel = str(item.get("relation", "")).strip().upper()
        evidence = str(item.get("evidence", "")).strip()

        # (1) không rỗng
        if not head or not tail or not rel or not evidence:
            continue
        # (2) ontology đóng
        if rel not in RELATIONS:
            continue
        # (3) evidence phải có thật trong trang
        if not evidence_ok(evidence, page_text):
            continue

        # (4) type lạ → ép "Feature"
        head_type = str(item.get("head_type", "")).strip()
        tail_type = str(item.get("tail_type", "")).strip()
        if head_type not in ENTITY_TYPES:
            head_type = "Feature"
        if tail_type not in ENTITY_TYPES:
            tail_type = "Feature"

        valid.append({
            "head": head, "head_type": head_type,
            "relation": rel,
            "tail": tail, "tail_type": tail_type,
            "evidence": evidence,
            "source": page["slug"],
        })

    return valid
def llm_layer(g: nx.MultiDiGraph, pages: list[dict]) -> list[dict]:
    cached: dict[str, list] = {}
    if TRIPLE_FILE.exists():
        for line in TRIPLE_FILE.read_text().splitlines():
            row = json.loads(line)
            cached.setdefault(row["source"], []).append(row)
        done = set(json.loads((config.OUT / "triples_done.json").read_text())) \
            if (config.OUT / "triples_done.json").exists() else set(cached)
    else:
        done = set()
    todo = [p for p in pages if p["slug"] not in done]
    if todo:
        print(f"  extracting triples from {len(todo)} pages with {config.WORKERS} workers ...")
        with TRIPLE_FILE.open("a") as f:
            for page, triples in zip(todo, llm.imap(extract_triples, todo)):
                cached[page["slug"]] = triples
                done.add(page["slug"])
                for t in triples:
                    f.write(json.dumps(t, ensure_ascii=False) + "\n")
        (config.OUT / "triples_done.json").write_text(json.dumps(sorted(done)))
    symbols = {canon(d["label"]): n for n, d in g.nodes(data=True) if d.get("type") == "Symbol"}
    triples = [t for p in pages for t in cached.get(p["slug"], [])]
    for t in triples:
        ids = []
        for name, typ in ((t["head"], t["head_type"]), (t["tail"], t["tail_type"])):
            key = canon(name)
            node = symbols.get(key) or f"ent:{key}"     # reuse the API symbol node when names match
            if node not in g:
                g.add_node(node, type=typ, label=name)
            ids.append(node)
        g.add_edge(ids[0], ids[1], relation=t["relation"], layer="llm", source=t["source"], evidence=t["evidence"])
    return triples


def derived_layer(g: nx.MultiDiGraph, min_shared: int = 2) -> None:
    """MENTIONED_IN from llm edges + RELATED from shared neighbours."""

    # ---------- 1) MENTIONED_IN: mỗi endpoint của llm edge -> trang nguồn ----------
    seen: set[tuple[str, str]] = set()           # (entity, page_id) đã thêm
    for u, v, d in list(g.edges(data=True)):     # list() để add_edge an toàn
        if d.get("layer") != "llm":
            continue
        source = d.get("source", "")
        if not source:
            continue
        page_id = f"page:{source}"
        if page_id not in g:
            continue
        for entity in (u, v):
            key = (entity, page_id)
            if key in seen:
                continue
            seen.add(key)
            g.add_edge(entity, page_id, relation="MENTIONED_IN",
                       layer="derived", source=source)

    # ---------- 2) concepts[page] = MENTIONS out-targets ∪ MENTIONED_IN in-sources ----------
    concepts: dict[str, set[str]] = defaultdict(set)
    for u, v, d in g.edges(data=True):
        rel = d.get("relation")
        if rel == "MENTIONS":                    # Page -> Symbol
            concepts[u].add(v)
        elif rel == "MENTIONED_IN":              # Entity -> Page
            concepts[v].add(u)

    # ---------- 3) RELATED giữa 2 trang chia sẻ >= min_shared khái niệm ----------
    page_ids = sorted(concepts)
    for i, a in enumerate(page_ids):
        for b in page_ids[i + 1:]:
            w = len(concepts[a] & concepts[b])
            if w >= min_shared:
                g.add_edge(a, b, relation="RELATED", layer="derived",
                           weight=w, source="derived")
                g.add_edge(b, a, relation="RELATED", layer="derived",
                           weight=w, source="derived")
# --------------------------------------------------------- stretch: similar layer
def similar_layer(g: nx.MultiDiGraph, min_jaccard: float = 0.5, min_pages: int = 3) -> int:
    """Stretch goal (not graded by tests): Entity -SIMILAR_TO-> Entity, both directions.

    Two Symbol/Entity nodes of the SAME type are similar when they appear on overlapping sets of
    pages: Jaccard(pages(a), pages(b)) >= min_jaccard, and each appears on >= min_pages pages.
    pages(x) = sources of MENTIONS edges into x  ∪  targets of MENTIONED_IN edges out of x.
    Edge attributes: relation="SIMILAR_TO", layer="similar", weight=round(jaccard, 2), source="similar".
    Returns the number of similar pairs (each pair adds two edges).
    Only runs with `python -m kb.graph_build --similar`, so the default graph stays unchanged.
    """
    # Part 5 — TODO: (stretch) Jaccard of the page sets of same-type concepts
    raise NotImplementedError("TODO(Part 5): (stretch) Jaccard of the page sets of same-type concepts")


# ------------------------------------------------------------------- build
def build(use_llm: bool = True, limit: int | None = None,
          similar: bool = False) -> tuple[nx.MultiDiGraph, dict]:
    pages = load_pages()[:limit] if limit else load_pages()
    g = nx.MultiDiGraph()
    llm.reset_usage()
    deterministic_layer(g, pages)
    if use_llm:
        llm_layer(g, pages)
    derived_layer(g)
    if similar:
        similar_layer(g)
    u = llm.reset_usage()
    save(g)
    stats = {"nodes": g.number_of_nodes(), "edges": g.number_of_edges(),
             "node_types": dict(Counter(d.get("type") for _, d in g.nodes(data=True)).most_common()),
             "relations": dict(Counter(d["relation"] for *_, d in g.edges(data=True)).most_common()),
             "calls": u.calls, "input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
             "llm_seconds": round(u.seconds, 1), "cost_usd": round(u.cost_usd(), 4)}
    if use_llm and not limit:
        from .compile_wiki import _save_index_cost
        if not u.calls:                     # every triple came from out/triples.jsonl: keep the cost that
            prev = _load_index_costs().get("graph", {})          # was paid when they were extracted
            stats.update({k: prev[k] for k in ("calls", "input_tokens", "output_tokens", "llm_seconds", "cost_usd")
                          if k in prev})
        _save_index_cost("graph", stats)
    if limit:
        print(f"  WARNING: out/graph.json now holds only {len(pages)} pages (smoke test, cost not recorded). "
              "Run `python -m kb.graph_build` without --limit before graph_rag or the benchmark.")
    return g, stats


def _load_index_costs() -> dict:
    path = config.OUT / "index_costs.json"
    return json.loads(path.read_text()) if path.exists() else {}


# node-link JSON names the edge endpoints "source"/"target" by default, which would overwrite the
# edge attribute source=<page slug> on save and drop it on load. Store the endpoints under other keys.
_ENDPOINTS = {"source": "from", "target": "to"}


def save(g: nx.MultiDiGraph) -> None:
    data = nx.node_link_data(g, edges="edges", **_ENDPOINTS)
    (config.OUT / "graph.json").write_text(json.dumps(data, ensure_ascii=False))
    flat = nx.MultiDiGraph()
    for n, d in g.nodes(data=True):
        flat.add_node(n, **{k: str(v) for k, v in d.items()})
    for u, v, d in g.edges(data=True):
        flat.add_edge(u, v, **{k: str(v_) for k, v_ in d.items()})
    nx.write_graphml(flat, config.OUT / "graph.graphml")


def load() -> nx.MultiDiGraph:
    path = config.OUT / "graph.json"
    if not path.exists():
        raise SystemExit("out/graph.json missing: run `python -m kb.graph_build` first")
    data = json.loads(path.read_text())
    if data["edges"] and "from" not in data["edges"][0]:
        raise SystemExit("out/graph.json uses the old format, which lost each edge's source page: rerun "
                         "`python -m kb.graph_build` (extracted triples are cached, so no new LLM calls)")
    return nx.node_link_graph(data, directed=True, multigraph=True, edges="edges", **_ENDPOINTS)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-llm", action="store_true", help="deterministic + derived layers only")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--similar", action="store_true", help="stretch: add SIMILAR_TO edges")
    args = ap.parse_args()
    _, stats = build(use_llm=not args.no_llm, limit=args.limit, similar=args.similar)
    print(json.dumps(stats, indent=2))
