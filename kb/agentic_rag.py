"""Part 3 — Agentic retrieval with a *sufficient context* check.

Flat RAG retrieves once and hopes. Here a cheap controller model looks at the evidence
gathered so far and decides (Joren et al., "Sufficient Context", ICLR 2025):

    sufficient?  -> answer
    otherwise    -> one more action: search(new query) | open_page(slug) | follow_links(slug)

until the evidence is sufficient or the step budget runs out.

    python -m kb.agentic_rag "Can I use the 3D view together with map mode?"
"""
from __future__ import annotations

import json
import sys
from functools import lru_cache

from . import llm
from .crawl import load_pages
from .flat_rag import format_chunks, generate
from .retriever import get_retriever

MAX_EVIDENCE_CHARS = 14000      # what the controller and the generator get to see
PAGE_CHARS = 5000               # open_page truncates long pages

JUDGE_SYSTEM = """You control retrieval for a question-answering agent over the Graph Nexus SDK docs.
Look at the question and the evidence collected so far. Evidence is SUFFICIENT only if a careful reader
could answer EVERY part of the question from it alone, without guessing.

Reply with one JSON object and nothing else:
{"sufficient": true|false,
 "missing": "<which part of the question is not yet supported; empty if sufficient>",
 "action": "answer" | "search" | "open_page" | "follow_links",
 "arg": "<search query, or a page slug from the evidence>"}

Actions:
- search: keyword search with a NEW query (name the API symbol or feature for the missing part).
- open_page: read the full page when a snippet is cut off or a section is clearly relevant.
- follow_links: list the pages a given page links to, when the answer is probably one hop away.
- answer: only when sufficient.
Tips: multi-part questions usually need one search per part. For "does X need / support Y" questions,
look for a second page that confirms or contradicts the first. Never repeat a previous action."""


@lru_cache(maxsize=1)
def _pages() -> dict[str, dict]:
    return {p["slug"]: p for p in load_pages()}


# --------------------------------------------------------------------------- tools
def tool_search(query: str, k: int = 4) -> list[dict]:
    return [{"id": c["id"], "slug": c["slug"], "text": c["text"]} for c in get_retriever().search(query, k)]


def tool_open_page(slug: str) -> list[dict]:
    page = _pages().get(slug.strip().strip("[]"))
    if not page:
        return []
    return [{"id": f"{page['slug']}#page", "slug": page["slug"],
             "text": f"{page['title']} (full page)\n\n{page['markdown'][:PAGE_CHARS]}"}]


def tool_follow_links(slug: str) -> list[dict]:
    page = _pages().get(slug.strip().strip("[]"))
    if not page:
        return []
    lines = [f"- {s}: {_pages()[s]['title']}" for s in page["links"] if s in _pages()]
    if page.get("next") in _pages():
        lines.append(f"- {page['next']}: {_pages()[page['next']]['title']} (next page)")
    return [{"id": f"{page['slug']}#links", "slug": page["slug"],
             "text": f"Pages linked from {page['slug']}:\n" + "\n".join(lines)}]


TOOLS = {"search": tool_search, "open_page": tool_open_page, "follow_links": tool_follow_links}


def _context(evidence: dict[str, dict]) -> str:
    text = format_chunks(list(evidence.values()))
    return text[-MAX_EVIDENCE_CHARS:] if len(text) > MAX_EVIDENCE_CHARS else text


# --------------------------------------------------------------------------- agent
def judge(question: str, evidence: dict[str, dict], history: list[dict]) -> dict:
    """Ask the fast model for a sufficiency verdict + next action."""
    context = _context(evidence) or "(no evidence collected yet)"
    
    # Lịch sử hành động — để model không đề xuất lại câu search cũ
    if history:
        prev = "\n".join(f"- {h['action']}({h['arg']!r})" for h in history)
    else:
        prev = "(none)"
    
    # Slug đã có — nhắc model đừng open_page lại
    seen = ", ".join(sorted({it["slug"] for it in evidence.values()})) or "(none)"
    
    user = (
        f"Question: {question}\n\n"
        f"Evidence collected so far:\n{context}\n\n"
        f"Previous actions (do NOT repeat):\n{prev}\n\n"
        f"Pages already in evidence: {seen}\n\n"
        f"Is the evidence sufficient to answer EVERY part of the question? "
        f"If not, give the single most useful next action."
    )
    
    # Gọi model FAST (rẻ) — lỗi mạng/API cũng không làm sập loop
    try:
        raw = llm.chat(user, system=JUDGE_SYSTEM, tier="fast")
    except Exception:
        raw = ""
    
    data = llm.parse_json(raw, default={}) or {}
    
    # ----- Chuẩn hoá an toàn (Hint 1) -----
    action = str(data.get("action", "answer") or "answer").strip().lower()
    if action not in TOOLS and action != "answer":
        action = "answer"                    # action lạ → coi như answer
    
    sufficient = bool(data.get("sufficient", False))
    missing = str(data.get("missing", "") or "")
    arg = str(data.get("arg", "") or "").strip().strip("[]\"'")
    
    # Đủ rồi → chốt answer, không cần arg
    if sufficient:
        action, arg = "answer", ""
    if action == "answer":
        arg = ""
    
    return {"sufficient": sufficient, "missing": missing, "action": action, "arg": arg}
def answer(question: str, max_steps: int = 4) -> dict:
    """Run the search → judge → action loop."""
    trace: list[dict] = []
    evidence: dict[str, dict] = {}
    
    # Bước 0: search ban đầu (không tính vào max_steps)
    for it in tool_search(question):
        evidence[it["id"]] = it
    
    sufficient = False
    for _ in range(max_steps):
        verdict = judge(question, evidence, trace)
        verdict["added"] = False
        trace.append(verdict)
        sufficient = verdict["sufficient"]
        
        # (1) Judge nói đủ → dừng
        if verdict["action"] == "answer":
            break
        
        # Gọi tool — bọc try/except để tool lỗi không giết loop
        try:
            new_items = TOOLS[verdict["action"]](verdict["arg"])
        except Exception:
            break
        
        # (2) Hành động không thêm bằng chứng mới → kẹt → dừng
        new = [it for it in new_items if it["id"] not in evidence]
        if not new:
            break
        
        for it in new:
            evidence[it["id"]] = it
        verdict["added"] = True
    # (3) Hết max_steps → vẫn generate, sufficient=False
    
    context = _context(evidence)
    
    # Cho phép generator từ chối nếu vẫn thiếu bằng chứng
    if not sufficient:
        context += (
            "\n\n(Note: the evidence above may not fully answer the question. "
            "If it does not, reply exactly: 'The documentation does not cover this.')"
        )
    
    try:
        answer_text = generate(question, context)
    except Exception as e:
        answer_text = f"(generation failed: {e})"
    
    pages = sorted({it["slug"] for it in evidence.values()})
    
    return {
        "answer": answer_text,
        "pages": pages,
        "steps": len(trace),          # số lần gọi judge
        "sufficient": sufficient,     # verdict cuối cùng
        "trace": trace,               # list verdict để debug
        "context_tokens": max(1, len(context) // 4),  # ước lượng ~4 chars/token
    }

if __name__ == "__main__":
    q = " ".join(sys.argv[1:]) or "Can I use the 3D view together with map mode?"
    out = answer(q)
    for i, t in enumerate(out["trace"], 1):
        print(f"step {i}: sufficient={t['sufficient']} -> {t['action']}({t['arg']})  missing: {t['missing'][:80]}")
    print("\n" + out["answer"])
    print("\npages:", ", ".join(out["pages"]))
    print(json.dumps({k: out[k] for k in ("steps", "sufficient", "context_tokens")}))
