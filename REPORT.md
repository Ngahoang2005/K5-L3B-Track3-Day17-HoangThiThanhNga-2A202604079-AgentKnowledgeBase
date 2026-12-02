# Báo cáo Lab Day 17 — Agent Knowledge Base


**Họ tên:** Hoàng Thị Thanh Nga | **MSSV:** 2A202604079 | **Provider / model:** `LLM_PROVIDER=openai`, `MODEL_STRONG=gpt-4o`, `MODEL_FAST=gpt-4o-mini`

## 0. Đọc hiểu repository

1. Cả sáu hệ thống dùng chung 25 câu hỏi và cùng model mạnh; các hệ thống có truy hồi dùng chung bộ sinh câu trả lời/prompt, còn `closed_book` là baseline không truy hồi. `run_one()` đặt lại bộ đếm usage quanh mỗi câu trả lời. `llm.imap()` giữ bộ đếm riêng cho từng thread và gộp usage của các worker dưới một lock. Tổng token/chi phí báo cáo cho từng hệ thống không gồm các lượt gọi judge.
2. Mỗi trang đã crawl lưu `url`, `title`, `section`, `prev`, `next`, `links`, `symbols` và `markdown`. Các trường điều hướng hỗ trợ duyệt qua các trang; `links` phục vụ việc đi theo liên kết và tạo cạnh của đồ thị; `symbols` tạo các mention trong đồ thị và giúp nhận diện thực thể API.
3. 25 câu hỏi gồm 13 single-hop, 4 multi-hop, 3 cross-component, 2 aggregation, 1 conflict và 2 unanswerable. Trước khi chạy benchmark, tôi dự đoán flat retrieval sẽ gặp khó nhất ở các câu multi-hop, cross-component và conflict, vì bằng chứng có thể nằm rải trên nhiều trang hoặc mâu thuẫn nhau.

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

**Nhận xét về corpus:** Corpus có 110 trang, dài từ 105 đến 41,246 ký tự, và 15 cặp gần trùng khác section; cặp Timeline JS/React gần nhất có Jaccard 0.979. Các chunk giống nhau có thể cạnh tranh khi truy hồi, trong khi câu hỏi nhiều trang và mâu thuẫn về xuất PDF cần bằng chứng từ nhiều nguồn. Một chunk có thể chỉ mang về một phiên bản hoặc một phía của mâu thuẫn mà không kéo theo phía còn lại.

## 2. Chunking, BM25, flat RAG

So sánh các trang truy hồi trong top-6 trên sáu câu hỏi (năm câu single-hop làm ví dụ và q11):

| Câu hỏi | Trang gold | Gold trong top-6 (`fixed`) | Gold trong top-6 (`heading`) |
|---|---|---:|---:|
| q01 hỗ trợ WebGL | `integrations-webgl` | 1/1 | 1/1 |
| q02 ép dùng Canvas | `integrations-webgl` | 1/1 | 1/1 |
| q03 layout mặc định | `basics-layout-basics` | 1/1 | 1/1 |
| q04 cách sắp xếp combo | `basics-combos`, `basics-layout-basics` | 2/2 | 2/2 |
| q05 self links | `features-self-links` | 1/1 | 1/1 |
| q11 mâu thuẫn PDF | `features-pdf-export`, `about-security`, `integrations-third-party-libraries` | 2/3 | 3/3 |
| **Tổng** | 9 lượt trang gold | **8/9** | **9/9** |

Trên toàn bộ câu hỏi trả lời được, `fixed` truy hồi 30/34 lượt trang gold (88.2%); `heading` truy hồi 31/34 (91.2%). Mẫu sáu câu hỏi là nhỏ. Breadcrumb của heading thêm tên trang và tên mục vào mỗi chunk, giúp BM25 khớp câu hỏi với đúng mục; ở q11, `heading` đưa được trang PDF Export vào top-6 còn `fixed` thì không. Tokenizer tách tên API có dấu chấm và camelCase (ví dụ `GraphNexus.webGLSupport` thành các từ thành phần), nên truy vấn ngôn ngữ tự nhiên có thể khớp với tài liệu API.

## 3. Vòng lặp agentic

| Câu hỏi | Số bước | Trace của judge | Kết quả |
|---|---:|---|---|
| Hỗ trợ WebGL trên thiết bị: "How can I check whether the user's device supports WebGL rendering in Nexus?" | 1 | `sufficient=True` -> `answer` | Trả lời bằng `GraphNexus.webGLSupport()`; trích dẫn `graph-nexus-integrations-webgl`. `context_tokens=266`. |
| Các liên kết đi ra từ `graph-nexus-features-self-links` | 2 | Bước 1: `sufficient=False` -> `follow_links(graph-nexus-features-self-links)`. Bước 2: `sufficient=True` -> `answer`. | Liệt kê Graph Nexus API Index, Graph Engine và Time Zones (trang kế tiếp). `context_tokens=665`. |
| q24: "How much does a commercial Nexus license cost per developer seat?" | 3 | Bước 1: tìm giá license. Bước 2: tìm lại với truy vấn ngắn hơn. Bước 3: lặp lại truy vấn đầu; judge vẫn `sufficient=False`. | Từ chối trả lời: tài liệu không nêu giá. Vòng lặp dừng khi lần tìm lặp lại không thêm bằng chứng mới. `context_tokens=1143`. |

Với ba lần chạy này, agentic thực hiện 6 lượt gọi judge (1 + 2 + 3) và 3 lượt gọi sinh câu trả lời, tổng cộng 9 lượt `llm.chat`. Flat sẽ cần 3 lượt gọi sinh, nên agentic dùng thêm 6 lượt trong mẫu này. Giá trị `context_tokens` của CLI là ước lượng (266, 665, 1143), không phải tổng token input/output, nên không dùng để so sánh chi phí token được.

## 4. Compiled wiki

| Chỉ số | Build wiki đầy đủ |
|---|---:|
| Trang nguồn | 110 |
| Chủ đề wiki | 22 |
| Trang gần trùng | 16 |
| Dòng mâu thuẫn (conflict) | 21 |
| Số lượt gọi LLM | 122 |
| Token input / output | 189,513 / 32,862 |
| Thời gian index | 585.4 giây |
| Chi phí index | $0.2814 (`out/index_costs.json`) |

- **Mâu thuẫn đã kiểm tra:** wiki đã biên dịch đánh dấu renderer mặc định ở `rendering-performance`: chế độ tự động trong `graph-nexus-about-performance`, đối lập với WebGL mặc định trong `graph-nexus-integrations-webgl`.
- **Đối chiếu nguồn:** trang performance khuyến nghị chế độ `auto`; trang WebGL ghi rằng Nexus 3.5 trở lên dùng WebGL mặc định.
- **Diễn giải:** đây có thể là khác biệt theo phiên bản chứ không phải mâu thuẫn trực tiếp. Dòng conflict hữu ích để nhắc kiểm tra trang nguồn, nhưng tự nó không chứng minh tài liệu mâu thuẫn.

### Đối chiếu mâu thuẫn PDF

Dòng trong `data/wiki/getting-started.md:25` ghi: **CONFLICT:** “Nexus supports PDF export with no dependency” [`[graph-nexus]`] vs “using PDF chart export requires importing PDFKit as a third-party plugin” [`[graph-nexus-about-security]`]. Đối chiếu trang gốc cho thấy đây là mâu thuẫn thực sự trong corpus hiện tại: `graph-nexus-features-pdf-export` nói PDF writer được tích hợp sẵn, không cần cài hoặc import thêm; `graph-nexus-about-security` và `graph-nexus-integrations-third-party-libraries` đều nói PDF export dùng PDFKit (có thể thêm SVG-to-PDFKit). Các câu này không nêu phiên bản, nên không có bằng chứng để giải thích là khác phiên bản như trường hợp renderer.

Wiki trích nguồn chưa chính xác ở vế “no dependency”: `[graph-nexus]` không phải trang PDF Export chứa phát biểu đó; citation đúng phải là `[graph-nexus-features-pdf-export]`. Vế cần PDFKit được dẫn tới trang security phù hợp, dù trang third-party libraries cũng xác nhận. Wiki vẫn đạt 1.0 ở q11 vì câu trả lời nhận ra và nêu cả hai phía của mâu thuẫn; judge chấm nội dung chính, không bắt lỗi citation sai trang. Kết quả này cho thấy điểm judge 1.0 không bảo đảm mọi dẫn nguồn đều chính xác.

## 5. Knowledge graph

**Tổng quan đồ thị:** 1,180 node và 4,835 cạnh. Các loại node:

| Loại node | Số lượng | Loại node | Số lượng |
|---|---:|---|---:|
| Page | 110 | Section | 11 |
| Symbol | 266 | Object | 11 |
| Option | 217 | Event | 20 |
| Feature | 198 | Value | 110 |
| Method | 93 | Component | 81 |
| Library | 44 | Mode | 19 |

| Lớp cạnh | Số lượng | Quan hệ và số lượng |
|---|---:|---|
| deterministic | 1,401 | MENTIONS 434; MEMBER_OF 415; LINKS_TO 347; IN_SECTION 110; NEXT 95 |
| LLM | 1,057 | PART_OF 356; CONFIGURED_BY 353; REQUIRES 142; DEFAULT_IS 98; INCOMPATIBLE_WITH 46; ALTERNATIVE_TO 30; IGNORES 19; REPLACED_BY 13 |
| derived | 2,377 | MENTIONED_IN 1,347; RELATED 1,030 |

**Kiểm định triple:** 1,113 triple ứng viên được parse từ các phản hồi trong cache. Bộ kiểm định chấp nhận 1,057 (94.97%), loại 48 do quan hệ/ontology không hợp lệ (4.31%) và loại 8 do bằng chứng không qua bước kiểm tra với trang nguồn (0.72%). Các nhóm này theo thứ tự của bộ kiểm định; ứng viên trượt ontology được đếm ở đó trước khi xét bằng chứng. Cả 110 phản hồi trích xuất đã có trong cache, nên phân tích này không gọi model thêm.

**Ba triple hữu ích đã đối chiếu với bằng chứng nguồn:**

- `map mode -[REQUIRES]-> Leaflet` [graph-nexus-about-security]: nguồn ghi map mode cần import Leaflet.
- `PDF export -[REQUIRES]-> PDFKit` [graph-nexus-about-security]: nguồn ghi xuất biểu đồ ra PDF cần PDFKit và tùy chọn thêm SVG-to-PDFKit.
- `chart.serialize -[IGNORES]-> aggregate links` [graph-nexus-features-aggregate-links]: nguồn ghi quá trình serialize bỏ qua việc gộp link.

**False positive lọt qua bộ lọc:** `aggregateBy -[DEFAULT_IS]-> transport` [examples-aggregatedlinks]. Bằng chứng nói đặt `aggregateBy` thành `transport` trong ví dụ đó, không nói `transport` là mặc định. Câu trích có trên trang nên qua được bước kiểm tra bằng chứng, nhưng không chứng minh quan hệ `DEFAULT_IS`.

## 6. GraphRAG

**q11:** "Does PDF export in Nexus require any third-party library?"

| Phương pháp | Trang truy hồi / đồ thị con | Trang gold tìm được |
|---|---|---:|
| Flat top-6 | `graph-nexus-integrations-third-party-libraries`, `graph-nexus-about-security`, `graph-nexus-basics-architecture`, `graph-nexus`, `graph-nexus-features-chart-export`, `graph-nexus-features-pdf-export` | 3/3 |
| GraphRAG có hub cut-off | `graph-nexus-features-pdf-export`, `graph-nexus-features-fonts-and-font-icons`, `graph-nexus-installing-using-graph-nexus-with-plain-javascript`, `graph-nexus-installing-using-graph-nexus-with-rollup`, `graph-nexus-about-performance`, `graph-nexus-basics-loading-data`; 242 node / 567 cạnh | 1/3 |

Hai phương pháp chỉ có chung `graph-nexus-features-pdf-export`. Câu trả lời của GraphRAG nói xuất PDF cần PDFKit và trích dẫn trang security, nhưng không chỉ ra mâu thuẫn trong tài liệu. Flat top-6 truy hồi đủ ba trang gold, gồm cả hai phía cần để nhận ra mâu thuẫn.

**Thí nghiệm hub cut-off:** dùng cùng seed và mở rộng hai hop, nâng `HUB_DEGREE` để không node nào bị cắt, kết quả là 551 node / 1,795 cạnh (+309 node, +1,228 cạnh). Sáu trang ngữ cảnh được chọn chỉ thay đổi ở chỗ `graph-nexus-about-performance` được thay bằng `graph-nexus`. Đồ thị mở rộng lớn hơn nhiều nhưng vẫn chỉ có 1/3 trang gold, nên bỏ hub cut-off không cải thiện độ phủ bằng chứng của q11 trong lần chạy này.

## 7. Benchmark

Benchmark đầy đủ: 25 câu hỏi x 6 hệ thống; cả 150 dòng kết quả đều hoàn tất với 0 lỗi hệ thống.

| Hệ thống | Accuracy | Gold-page recall | Độ trễ (s) | Số lượt gọi LLM | Token in / out | Chi phí / câu (USD) | Lỗi |
|---|---:|---:|---:|---:|---:|---:|---:|
| closed_book | 22% | 0% | 2.29 | 1.0 | 52 / 77 | 0.0009 | 0 |
| flat | 96% | 93% | 2.04 | 1.0 | 1,000 / 58 | 0.0026 | 0 |
| agentic | 96% | 92% | 4.61 | 2.6 | 2,464 / 110 | 0.0025 | 0 |
| wiki | 72% | 92% | 1.46 | 1.0 | 1,070 / 30 | 0.0024 | 0 |
| graph | 76% | 72% | 1.96 | 1.0 | 2,289 / 53 | 0.0051 | 0 |
| hybrid | 96% | 98% | 1.96 | 1.0 | 2,469 / 59 | 0.0055 | 0 |

**Accuracy theo loại câu hỏi:** aggregation: agentic 100%; single-hop: flat, agentic, hybrid 100%; multi-hop: flat, wiki, hybrid 100%; cross-component: flat, agentic, hybrid 100%; conflict: wiki 100% (n=1); unanswerable: flat, agentic, wiki, graph, hybrid 100%. Nhiều loại có mẫu rất nhỏ, đặc biệt là conflict (một câu).

### Đọc kỹ bốn câu đại diện theo loại

- **q07 — aggregation:** Flat và hybrid cùng có recall 1.0 nhưng chỉ được 0.5 vì câu trả lời bỏ sót betweenness; agentic đạt 1.0 sau hai bước. Vậy vấn đề không phải thiếu trang nguồn: bằng chứng đã được truy hồi, nhưng một lượt sinh trực tiếp không gom đủ các thành phần aggregation mà câu hỏi yêu cầu. Vòng lặp agentic có thêm cơ hội nhận ra phần còn thiếu và tìm/đưa nó vào câu trả lời.
- **q11 — conflict:** Flat và hybrid có recall 1.0 nhưng chỉ được 0.5 vì câu trả lời chọn một phía thay vì nói rõ hai phát biểu trái nhau. Đây chủ yếu là lỗi tổng hợp/diễn giải bằng chứng ở bước sinh, không phải lỗi truy hồi. Wiki nêu cả hai phía nên được 1.0, mặc dù citation cho phát biểu “không cần dependency” sai trang như đã ghi ở mục 4.
- **q14 — cross-component:** Flat, agentic và hybrid đạt 1.0. Wiki có recall 1.0, còn graph 0.5; cả wiki lẫn graph đều từ chối trả lời và nhận 0. Với wiki, thông tin bị mất khi biên dịch: `data/wiki/timeline-migration.md` không giữ lại khẳng định cụ thể ở trang React migration rằng mọi thay đổi đều áp dụng như nhau cho React component. Với graph, một trang gold còn thiếu ngay ở truy hồi. Đây là hai lỗi khác nhau: mất chi tiết lúc biên dịch và thiếu nguồn lúc truy hồi.
- **q18 — multi-hop:** Gold cần cả ba ý: thay đổi sẽ có trong major version tương lai, báo trước ít nhất sáu tháng, và major version xuất hiện khoảng mỗi năm một lần. Trang upgrading nêu nhịp major khoảng mỗi năm một lần; trang deprecation nêu thông báo trước sáu tháng. Agentic dừng sau một bước, recall 0.5, và không lấy/không đưa được ý về chu kỳ hằng năm vào câu trả lời. Đây là ví dụ vòng lặp dừng sớm khi judge đã đánh giá context đủ.

### Đối chiếu dự đoán ban đầu và độ tin cậy của judge

Dự đoán ở mục 0 rằng flat sẽ yếu ở conflict được xác nhận bởi q11 (0.5), nhưng dự đoán flat yếu ở cross-component không đúng với benchmark: flat đạt 1.0 ở q14. Kết luận flat đạt 100% multi-hop cũng không vững: ở q18, flat chỉ nêu hai trong ba ý bắt buộc nhưng judge vẫn cho 1.0. Nếu chấm tay q18 là 0.5, flat và hybrid giảm từ 100% xuống 87.5% trên bốn câu multi-hop; agentic và graph cũng ở 87.5%, còn wiki từ 100% xuống 75%. Vì vậy chưa thể kết luận flat thắng multi-hop.

q18 phơi bày lỗi judge rõ: flat và hybrid thiếu ý “major khoảng mỗi năm một lần” nhưng được 1.0; wiki trả lời “The documentation does not cover this” dù thông tin có trong corpus, cũng được 1.0; agentic và graph bị 0.5 vì thiếu đúng ý đó. Khi đối chiếu tay cả năm hệ thống trên q18, chỉ agentic và graph khớp mức 0.5 mong đợi (2/5). Do đó, đưa q18 vào kiểm tra thủ công là cần thiết; mẫu kiểm tra ban đầu 5/5 của flat thành 5/6 khi bổ sung q18, và năm câu ban đầu chưa đủ đại diện để xác nhận độ tin cậy của judge hay kết luận theo loại câu.

**Recall không đảm bảo câu trả lời đúng.** Wiki truy hồi đủ trang gold cho q13 (recall 1.0) nhưng được 0 điểm: câu trả lời bỏ sót chi tiết migration bắt buộc. Wiki cũng có recall đầy đủ và điểm 0 ở q14, q15 và q20, nơi nó từ chối trả lời sai. Truy hồi có thể tìm đúng nguồn mà bước sinh vẫn bỏ sót hoặc nói sai thông tin.

**Điểm hòa vốn index, theo chi phí truy vấn đã cấu hình:** wiki tốn $0.2814 để index và tiết kiệm khoảng $0.000138 mỗi truy vấn so với flat ($0.002439 so với $0.002577), tức cần khoảng 2,039 câu hỏi để bù chi phí index nếu chỉ tính chi phí token sinh. Wiki đạt 72% so với 96% của flat, nên điểm hòa vốn chỉ dựa trên chi phí này bỏ qua chất lượng. Index graph tốn $0.9074; chi phí truy vấn của graph ($0.005104) vốn đã cao hơn flat, nên không có điểm hòa vốn chi phí so với flat ở mức giá này. Hybrid cũng đắt hơn mỗi truy vấn ($0.005526).

**Kiểm tra judge thủ công:** với năm câu flat ban đầu, q01 (1), q07 (0.5), q11 (0.5), q24 (1), q25 (1), đánh giá tay khớp 5/5. Sau khi thêm q18, mức kỳ vọng cho flat ở q18 là 0.5 vì thiếu ý major khoảng mỗi năm một lần; judge đã cho 1.0, nên mức khớp là 5/6. Kiểm tra cả năm hệ thống ở q18 cho thấy chỉ agentic và graph khớp mức 0.5 (2/5). Judge dùng cùng model với bước sinh và có thể bỏ qua ý bắt buộc hoặc chấp nhận câu từ chối sai; vì vậy cần chấm tay thêm các câu, nhất là multi-hop.

**Paired bootstrap, 1,000 lần lấy mẫu lại trên điểm của 25 câu hỏi (khoảng phân vị 95%):** so với flat, agentic chênh 0 điểm phần trăm (CI -6 đến +6), hybrid 0 (CI 0 đến 0), wiki -24 (CI -40 đến -8) và graph -20 (CI -34 đến -8). Với cỡ mẫu này, không có bằng chứng về khác biệt accuracy giữa flat, agentic và hybrid; khoảng tin cậy của wiki và graph nằm dưới 0 trong lần chạy này.

Các khoảng này dùng nhãn judge tự động ban đầu; lỗi ở q18 làm cho kết luận theo nhóm câu và so sánh accuracy chỉ mang tính tạm thời cho tới khi chấm tay lại các câu liên quan.

**Hạn chế và chi phí:** 25 câu hỏi, một lần chạy benchmark và chỉ một câu conflict làm hạn chế khả năng khái quát. Chi phí dùng `PRICE_*` từ `.env` và benchmark không gồm chi phí gọi judge. Tổng chi phí index cộng sinh câu trả lời của benchmark được ghi nhận khoảng $1.6642; đây không phải toàn bộ hóa đơn của provider vì không tính các lượt gọi judge và các lần chạy tương tác trước đó.

## 8. Khuyến nghị

Với corpus SDK này, tôi sẽ dùng flat RAG làm mặc định: nó ngang agentic và hybrid ở mức accuracy 96%, gold-page recall 93%, và tốn khoảng $0.0026 mỗi truy vấn mà không cần build index riêng. Hybrid đáng cân nhắc khi cần độ phủ bằng chứng rộng hơn: đạt recall 98% và accuracy 96%, nhưng tốn khoảng gấp đôi mỗi truy vấn cộng thêm index graph. Tôi sẽ không chọn riêng compiled wiki hay graph từ kết quả này: cả hai có accuracy thấp hơn flat, và graph còn có recall thấp hơn cùng chi phí truy vấn cao hơn. Tôi sẽ tiếp tục kiểm tra các câu conflict như q11 vì ở đó chỉ wiki được 1.0; flat, agentic, graph và hybrid được 0.5, còn `closed_book` được 0.0.
