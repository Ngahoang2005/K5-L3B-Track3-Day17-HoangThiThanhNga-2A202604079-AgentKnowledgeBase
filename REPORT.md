# Báo cáo Lab Day 17 — Agent Knowledge Base


**Họ tên:** Hoàng Thị Thanh Nga | **MSSV:** 2A202604079 | **Provider / model:** `LLM_PROVIDER=openai`, `MODEL_STRONG=gpt-4o`, `MODEL_FAST=gpt-4o-mini`

## 0. Đọc repo (mục 0.1)

1. Vì sao benchmark công bằng giữa các hệ thống? Token của các thread song song được cộng vào đâu?
2. Metadata của một trang trong `data/raw/`; `prev/next`, `links`, `symbols` dùng ở phần nào?
3. Các loại câu hỏi trong `questions.json`; loại nào bạn đoán flat RAG sẽ thua (ghi lại để đối chiếu ở mục 7)?

## 1. Khám phá corpus

| Section | Số trang | Độ dài TB (chars) | Dài nhất | Ngắn nhất |
|---|---:|---:|---|---|
| about | 5 | 2,659 | `graph-nexus-about-accessibility` (3,931) | `graph-nexus-about-deprecation-process` (1,575) |
| basics | 8 | 6,244 | `graph-nexus-basics-combos` (16,080) | `graph-nexus-basics-architecture` (1,245) |
| best-practices | 7 | 3,965 | `graph-nexus-best-practices-resizing-components` (7,957) | `graph-nexus-best-practices-obfuscation-requirements` (1,146) |
| examples | 13 | 573 | `examples` (2,339) | `examples-teammessages` (105) |
| features | 12 | 5,374 | `graph-nexus-features-node-and-combo-styling` (13,239) | `graph-nexus-features-right-to-left-text` (1,578) |
| graph-nexus | 3 | 11,706 | `graph-nexus-api` (19,027) | `graph-nexus` (1,733) |
| installing | 10 | 3,906 | `graph-nexus-installing-using-graph-nexus-with-plain-javascript` (7,855) | `graph-nexus-installing-importing-graph-nexus` (841) |
| integrations | 6 | 3,239 | `graph-nexus-integrations-neo4j-tutorial` (9,116) | `graph-nexus-integrations-angular-reference` (1,435) |
| site | 1 | 3,759 | `site` (3,759) | `site` (3,759) |
| timeline-js | 24 | 4,095 | `graph-nexus-timeline-js-api` (41,246) | `graph-nexus-timeline-js-updating` (249) |
| timeline-react | 21 | 4,047 | `graph-nexus-timeline-react-api` (34,757) | `graph-nexus-timeline-react-instance-methods` (377) |

Tổng corpus: 110 trang. Trang dài nhất toàn corpus: `graph-nexus-timeline-js-api` (41,246 chars); ngắn nhất: `examples-teammessages` (105 chars).

Với ngưỡng Jaccard >= 0.5 và chỉ so các trang khác section, có 15 cặp gần trùng. Cặp cao nhất: `graph-nexus-timeline-js-handling-time` ↔ `graph-nexus-timeline-react-handling-time` (0.979). Top symbols theo số trang: `Chart.load` (12), `Chart.layout` (10), `Chart.foreground` (8), `Graph.neighbours`, `Chart.merge`, `Chart.expand`, `Chart.options`, `Chart.setProperties` (mỗi symbol 6).

**Nhận xét của em (2-4 câu):** [Tự viết nhận xét dựa trên kết quả: chọn một ví dụ lặp giữa timeline-js và timeline-react, rồi giải thích nó có thể làm chunk retrieval khó như thế nào. Nếu thấy thông tin rải nhiều trang hoặc mâu thuẫn, nêu ví dụ cụ thể.]

## 2. Chunking, BM25, flat RAG

| Câu hỏi | Gold page | `fixed` top-6 có gold? | `heading` top-6 có gold? |
|---|---|---|---|
| … | … | … | … |

Vì sao breadcrumb và tokenizer tách `camelCase` giúp BM25?

## 3. Agentic loop

| Question | Steps | Judge trace | Result |
|---|---:|---|---|
| WebGL device support: "How can I check whether the user's device supports WebGL rendering in Nexus?" | 1 | `sufficient=True` -> `answer` | Answered with `GraphNexus.webGLSupport()`; cited `graph-nexus-integrations-webgl`. `context_tokens=266`. |
| Outgoing links from `graph-nexus-features-self-links` | 2 | Step 1: `sufficient=False` -> `follow_links(graph-nexus-features-self-links)`. Step 2: `sufficient=True` -> `answer`. | Listed Graph Nexus API Index, Graph Engine, and Time Zones (next page). `context_tokens=665`. |
| q24: "How much does a commercial Nexus license cost per developer seat?" | 3 | Step 1: search for license cost. Step 2: search again with a shorter query. Step 3: repeats the first query; judge remains `sufficient=False`. | Abstained: docs do not cover the price. The loop stopped when the repeated search added no new evidence. `context_tokens=1143`. |

For these three runs, agentic made 6 judge calls (1 + 2 + 3) and 3 generation calls, for 9 `llm.chat` calls total. Flat would make 3 generation calls, so agentic used 6 additional calls in this sample. The CLI `context_tokens` values are estimates (266, 665, 1143), not total input/output token counts, so they cannot be used as the token-cost comparison.

## 4. Compiled wiki

| Metric | Full wiki build |
|---|---:|
| Source pages | 110 |
| Wiki topics | 22 |
| Near-duplicate pages | 16 |
| Conflict lines | 21 |
| LLM calls | 122 |
| Input / output tokens | 189,513 / 32,862 |
| Index time | 585.4 seconds |
| Index cost | $0.2814 (`out/index_costs.json`) |

- **Conflict checked:** the compiled wiki flags the default renderer under `rendering-performance`: automatic mode in `graph-nexus-about-performance` versus WebGL by default in `graph-nexus-integrations-webgl`.
- **Source check:** the performance page recommends the `auto` mode; the WebGL page specifies that Nexus 3.5 and later use WebGL by default.
- **Interpretation:** this may be a version-specific difference rather than a direct contradiction. The conflict line is useful as a prompt to check the source pages, but does not by itself prove the documentation contradicts itself.

## 5. Knowledge graph

**Graph totals:** 1,180 nodes and 4,835 edges. Node types:

| Node type | Count | Node type | Count |
|---|---:|---|---:|
| Page | 110 | Section | 11 |
| Symbol | 266 | Object | 11 |
| Option | 217 | Event | 20 |
| Feature | 198 | Value | 110 |
| Method | 93 | Component | 81 |
| Library | 44 | Mode | 19 |

| Edge layer | Count | Relations and counts |
|---|---:|---|
| deterministic | 1,401 | MENTIONS 434; MEMBER_OF 415; LINKS_TO 347; IN_SECTION 110; NEXT 95 |
| LLM | 1,057 | PART_OF 356; CONFIGURED_BY 353; REQUIRES 142; DEFAULT_IS 98; INCOMPATIBLE_WITH 46; ALTERNATIVE_TO 30; IGNORES 19; REPLACED_BY 13 |
| derived | 2,377 | MENTIONED_IN 1,347; RELATED 1,030 |

**Triple validation:** 1,113 candidate triples were parsed from the cached responses. The validator accepted 1,057 (94.97%), rejected 48 for invalid relation/ontology (4.31%), and rejected 8 for evidence that did not pass the page check (0.72%). These categories follow the validator's order; a candidate failing ontology is counted there before evidence is checked. All 110 extraction responses were already cached, so this analysis made no new model calls.

**Three useful triples checked against their source evidence:**

- `map mode -[REQUIRES]-> Leaflet` [graph-nexus-about-security]: the source says map mode requires importing Leaflet.
- `PDF export -[REQUIRES]-> PDFKit` [graph-nexus-about-security]: the source says PDF chart export requires PDFKit and optionally SVG-to-PDFKit.
- `chart.serialize -[IGNORES]-> aggregate links` [graph-nexus-features-aggregate-links]: the source says serialization ignores link aggregation.

**False positive that passed the filter:** `aggregateBy -[DEFAULT_IS]-> transport` [examples-aggregatedlinks]. The evidence says to set `aggregateBy` to `transport` in that example; it does not say `transport` is the default. The quote exists on the page, so the evidence check passes, but it does not support the `DEFAULT_IS` relation.

## 6. GraphRAG

**q11:** "Does PDF export in Nexus require any third-party library?"

| Method | Retrieved pages / subgraph | Gold pages found |
|---|---|---:|
| Flat top-6 | `graph-nexus-integrations-third-party-libraries`, `graph-nexus-about-security`, `graph-nexus-basics-architecture`, `graph-nexus`, `graph-nexus-features-chart-export`, `graph-nexus-features-pdf-export` | 3/3 |
| GraphRAG with hub cut-off | `graph-nexus-features-pdf-export`, `graph-nexus-features-fonts-and-font-icons`, `graph-nexus-installing-using-graph-nexus-with-plain-javascript`, `graph-nexus-installing-using-graph-nexus-with-rollup`, `graph-nexus-about-performance`, `graph-nexus-basics-loading-data`; 242 nodes / 567 edges | 1/3 |

The two methods share only `graph-nexus-features-pdf-export`. GraphRAG's generated answer said PDF export requires PDFKit and cited the security page, but did not flag the documented disagreement. Flat top-6 retrieved all three gold pages, including both sides needed to identify the conflict.

**Hub cut-off experiment:** using the same seeds and two-hop expansion with `HUB_DEGREE` raised so no node was cut off produced 551 nodes / 1,795 edges (+309 nodes, +1,228 edges). The selected six context pages changed only by replacing `graph-nexus-about-performance` with `graph-nexus`. The expanded graph was much larger but still included only 1/3 gold pages, so removing the hub cut-off did not improve q11 evidence coverage in this run.

## 7. Benchmark

Dán bảng chính từ `out/benchmark.md`:

| system | accuracy | gold-page recall | latency (s) | LLM calls | tokens in / out | cost / q (USD) | errors |
|---|---|---|---|---|---|---|---|

1. Hệ thống thắng ở từng loại câu, và vì sao (1–2 câu cụ thể làm dẫn chứng): …
2. Recall có giải thích được accuracy không? Trường hợp recall cao mà vẫn sai: …
3. Điểm hoà vốn của wiki / graph (cách tính và kết quả): …
4. Kiểm tra tay 5 câu: đồng ý với judge …/5. Thiên lệch có thể có khi judge cùng model với generator: …

Giới hạn của kết quả (cỡ mẫu, số lần chạy, giá token có thật hay placeholder): …

## 8. Khuyến nghị


(3–5 câu, dựa trên số liệu ở mục 7.)
