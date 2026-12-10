# Báo cáo Day 24 · Track 3 · Tô Minh Thành · 2A202603439

Fork: https://github.com/thanh211124/K5-L3A-Track3-Day24-ToMinhThanh-2A202603439-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: `90c0a3a` ("Du doan thi nghiem", trước lần chạy `fault=0` lúc 2026-12-10T04:24:19Z trong `runs.csv`)

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Không có lỗi tiêm nên không lời gọi nào phải retry. Lần chạy `dev` (cùng code) có `requests=370`, `server_calls=370`. |
| `fault=0.05` | ≈ 19 (khoảng 10–30) | 0 | Mỗi lần gọi server lỗi với xác suất 0,05, độc lập. Số retry kỳ vọng ≈ 370 × (0,05 + 0,05²) ≈ 19. Một lời gọi chỉ thành fallback khi cả 3 lần thử đều lỗi: 0,05³ = 1,25·10⁻⁴, nhân 370 lời gọi ≈ 0,05 case, nên gần như chắc chắn 0. |
| `fault=0.2` | ≈ 89 (khoảng 70–110) | ≈ 3 (khoảng 0–6) | Số retry kỳ vọng ≈ 370 × (0,2 + 0,2²) ≈ 89. Xác suất một lời gọi hỏng cả 3 lần = 0,2³ = 0,008; 370 × 0,008 ≈ 3 lời gọi hỏng, mỗi lời gọi hỏng kéo cả case về fallback (`gateway.call` raise `GatewayError`). `server_calls` ≈ `requests` + `retries` vì mỗi retry là một lời gọi thật tới server; `requests` giảm nhẹ vì case fallback dừng sớm, bỏ các lời gọi sau. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

- `fault=0`: đúng hoàn toàn (`retries=0`, `fallback_cases=0`, `server_calls=requests=370`).
- `fault=0.05`: `retries=23` so với dự đoán ≈ 19, nằm trong khoảng 10–30; `fallback_cases=0` đúng.
  Lệch +4 là dao động ngẫu nhiên: số lỗi tiêm theo phân phối nhị thức với độ lệch chuẩn ≈ √(370 ×
  0,05 × 0,95) ≈ 4,2, nên 23 chỉ cách kỳ vọng khoảng 1 độ lệch chuẩn.
- `fault=0.2`: `retries=102` so với dự đoán ≈ 89 (vẫn trong khoảng 70–110); `fallback_cases=4` so
  với ≈ 3 (trong khoảng 0–6). Dự đoán số retry thấp hơn thực tế vì hai lý do: (1) dao động ngẫu
  nhiên (độ lệch chuẩn ≈ √(370 × 0,2 × 0,8) ≈ 7,7 lỗi ở lần thử đầu); (2) công thức p + p² bỏ qua
  việc mỗi lời gọi hỏng hẳn cũng tốn đủ 2 retry. Tôi cũng dự đoán đúng hướng nhưng chưa ước lượng
  `requests` giảm bao nhiêu: thực tế 363 so với 370 (giảm 7) vì 4 case fallback dừng giữa chừng.
  Không có dự đoán nào sai về cơ chế.

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | `c1cbf8ac4ac4` | 370 | 370 | 0 | 0 | 0 |
| `fault=0.05` | `c1cbf8ac4ac4` | 370 | 393 | 23 | 0 | 0 |
| `fault=0.2` | `c1cbf8ac4ac4` | 363 | 465 | 102 | 4 | 4 |

Lần chạy `final` (server khởi động lại, không `--fault-rate`, cùng `workflow_sha`): 370 / 370 / 0 / 0
/ 0. Bài nộp chấm theo lần chạy này.

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- **Retry che được lỗi tới mức `fault` nào?** Ở `fault=0.05`, 23 lỗi 503 đều được retry che hết:
  `failures=0`, `fallback_cases=0`, 100/100 case có kết luận từ evidence. Ở `fault=0.2`, retry che
  được 98 trong 102 lần lỗi phải retry, nhưng 4 lời gọi lỗi cả 3 lần (`failures=4`), tức 4/363
  lời gọi logic ≈ 1,1 %, kéo 4/100 case về fallback. Với `max_attempts=3`, xác suất một lời gọi hỏng
  hẳn là p³: 0,000125 ở `fault=0.05` (≈ 0,05 lời gọi trên 370) và 0,008 ở `fault=0.2` (≈ 3 lời gọi).
  Vậy fallback bắt đầu xuất hiện khi `fault` khoảng 0,1–0,2: ở 0,1 kỳ vọng 370 × 0,001 ≈ 0,4 lời gọi
  hỏng mỗi lần chạy.
- **Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu?** `requests` đếm
  lời gọi logic của agent, `server_calls` đếm mọi lần thử thật sự tới server. Mỗi retry là một lần
  gọi server thêm cho cùng một request, nên `server_calls = requests + retries`: ở `fault=0.05`
  393 = 370 + 23 (+6,2 %); ở `fault=0.2` 465 = 363 + 102 (+28,1 %). Ở `fault=0` hai số bằng nhau
  (370). `cache_hits=0` ở cả 3 điều kiện vì mỗi agent chỉ gọi mỗi `(case_id, tool, args)` một
  lần, nên idempotency không cần chặn lời gọi trùng trong lần chạy thật.
- **Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case?**

  | Case | Lời gọi hỏng sau 3 lần thử | Kết luận ở `fault=0` / `final` | Kết luận ở `fault=0.2` |
  |---|---|---|---|
  | `L3A_MOCK_002` | `get_order` | `late_delivery_logistics`, hoàn 23,70 BRL | `insufficient_evidence`, 0 BRL, confidence 0,2 |
  | `L3A_MOCK_010` | `get_order_items` | `unavailable_order_paid`, hoàn 1528,99 BRL | `insufficient_evidence`, 0 BRL |
  | `L3A_MOCK_063` | `get_shipment` | `late_delivery_seller`, hoàn 7,79 BRL, có `data_conflicts` | `insufficient_evidence`, 0 BRL |
  | `L3A_MOCK_096` | `get_policy(payments)` | `duplicate_charge`, hoàn 49,69 BRL | `insufficient_evidence`, 0 BRL |

  Fallback không bịa kết luận: 4 case đều ra `insufficient_evidence` / `needs_investigation`,
  không hoàn tiền, `ESCALATE_TO_MANUAL_REVIEW`. Cái giá là 4 khách đáng được hoàn tổng cộng
  1610,17 BRL phải chờ người xử lý, và nếu nộp lần chạy này thì 4 case này sai nghiệp vụ và thiếu
  evidence bắt buộc. Case `L3A_MOCK_096` cho thấy kể cả khi đã có đủ evidence thanh toán, thiếu
  policy vẫn bị fallback vì số tiền hoàn phải lấy theo policy.

## 2. Naive so với resilient (`day24 simulate`)

```text
scenario           naive   calls | resilient calls retry dedup llm           detail
-----------------------------------------------------------------------------------
happy_path         OK          4 | OK            4     0     0 -
transient_timeout  CRASH       2 | OK            3     1     0 -             naive: TimeoutError: MCP tool get_payments timed out
server_503_twice   CRASH       1 | OK            4     2     0 -             naive: RuntimeError: MCP tool get_order failed: 503 service unavailable
hung_call          OK          2 | OK            3     1     0 -
full_outage        CRASH       2 | FALLBACK      4     2     0 -             transient -> insufficient_evidence
not_found          CRASH       1 | FALLBACK      1     0     0 -             not_found -> insufficient_evidence
bad_response       CRASH       2 | FALLBACK      2     0     0 -             invalid_response -> insufficient_evidence
duplicate_calls    OK          5 | OK            2     0     3 -
llm_primary_down   CRASH       1 | OK            1     0     0 secondary     naive: LLMError: overloaded
llm_bad_json       CRASH       1 | OK            1     0     0 secondary     naive: ValueError: no JSON object in response
llm_all_down       CRASH       1 | FALLBACK      1     0     0 rule_fallback LLM down -> rule
```

Tổng: naive crash ở 8/11 kịch bản; resilient không crash kịch bản nào (7 OK, 4 FALLBACK an toàn).

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó:

- **`server_503_twice`** (naive crash sau 1 lời gọi): server trả 503 hai lần liên tiếp. Naive gọi
  thẳng nên exception `RuntimeError: ... 503 service unavailable` làm sập cả lượt chạy.
  `classify()` thấy marker `"503"` / `"unavailable"` trong `TRANSIENT_MARKERS` nên xếp loại
  `ErrorKind.TRANSIENT`; `_call_with_retry()` chờ theo `RetryPolicy.delay()` (0,5 s rồi 1 s, jitter
  ±25 %) và thử lại, lần thứ 3 thành công: resilient OK với 4 lời gọi, 2 retry. Đây cũng là đường
  đi của 102 retry trong lần chạy `fault=0.2`.
- **`duplicate_calls`** (naive gọi trùng): naive gửi 5 lời gọi tới server cho cùng các request,
  resilient chỉ gửi 2 và gộp 3 lời gọi còn lại (`dedup=3`). Cơ chế: `idempotency_key(case_id,
  tool, args)` + `_results` (cache kết quả thành công) + `_inflight` (lời gọi đồng thời cùng key
  chờ chung một future). Điều này quan trọng vì server cấp `evidence_ref` mới và ghi audit cho mỗi
  lời gọi, nên gọi trùng sinh ra nhiều ref cho cùng một dữ kiện.

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.
Ref lấy từ lần chạy `final`.

### 3.1 Một case `insufficient_evidence`

**`L3A_MOCK_007`**. Khách nói: "I paid for order 17730abf... and never heard back. What happened?"

- Coordinator giao `LOOKUP_ORDER` cho order-agent; order-agent gọi `get_order` → `found=false`,
  ref `ev_MOCK_pDqzBR33wStjjEesrS33hwX2sFG1ALD-`, handoff `ORDER_NOT_FOUND`.
- Coordinator dừng ở đây, không gọi payment/shipment: không có đơn thì không có `order_id` hợp lệ
  để hỏi các nguồn khác, và gọi thêm chỉ tạo evidence không liên quan.
- Kết luận: `insufficient_evidence`, `needs_investigation`, confidence 0,25, hoàn 0 BRL, hành động
  `REQUEST_ORDER_DETAILS_FROM_CUSTOMER` + `ESCALATE_TO_MANUAL_REVIEW`; trích dẫn đúng ref
  `found=false` (bằng chứng của sự vắng mặt). Verifier `PASS`.
- Vì sao không phải `unsupported_claim`: `unsupported_claim` cần evidence **nói ngược** lời khách
  (ví dụ đơn có thật và giao đúng hạn). Ở đây không có dữ liệu nào để đối chiếu với lời khách
  ("đã trả tiền"), nên chỉ có thể nói "không đủ evidence". 9/100 case thuộc loại này (007, 019,
  027, 028, 031, 036, 042, 061, 079), đều là đơn không tồn tại.

### 3.2 Một case có `data_conflicts`

**`L3A_MOCK_021`**. Khách nói: "Order be8e8221... arrived 22 days late. I want compensation."

- order-agent: `get_order` (`ev_MOCK_V4omvJ6NeOYMpmx7pHmL5oWfxqzWXXa3`): `order_delivered_customer_date`
  = 2018-01-08 17:35:24, ngày hẹn 2017-12-18; `get_order_items`
  (`ev_MOCK_S4uT72qal9D_-l7SPT8c8Zu5YPaBsYHz`): 1 item, `shipping_limit_date` 2017-12-04 03:31:44,
  `freight_value` 14,10.
- shipment-agent: `get_shipment` (`ev_MOCK__39SgiU8QD5eWfXexesEmA_9W3Cpz1Tq`): `delivered_at` =
  2018-01-09 19:35:24, `handed_to_carrier_at` 2017-11-29 18:59:01, carrier `carrier_loggi`.
- Hai nguồn lệch nhau về ngày giao (01-08 so với 01-09) nên policy-agent lấy
  `get_policy(late_delivery)` (`ev_MOCK_XSjESeBSRYbJdoVARUiLiuhqT3-SdWRf`) và
  `get_policy(data_sources)` (`ev_MOCK_2mMYrSvgrp0L-ru6K-6ouNnZwV3fu544`): "Carrier tracking
  (shipment) is authoritative over the order record". Ghi `data_conflicts`: `field=delivered_at`,
  `sources=[order, shipment]`, `selected_source=shipment`,
  `resolution_code=CARRIER_TRACKING_AUTHORITATIVE`.
- Suy luận: theo ngày lịch, 2018-01-09 > 2017-12-18 → trễ 22 ngày (khớp lời khách; nếu dùng nguồn
  order thì là 21 ngày). Bàn giao 2017-11-29 18:59 trước hạn 2017-12-04 03:31 → không phải lỗi
  seller → `late_delivery_logistics`, bên chịu trách nhiệm `logistics_provider` `carrier_loggi`,
  hoàn phí ship 14,10 BRL theo policy, confidence 0,87 (0,92 trừ 0,05 vì có xung đột). Ở case này
  xung đột không đổi kết luận (cả hai nguồn đều trễ), nhưng vẫn phải ghi lại.

### 3.3 Một case bạn làm sai hoặc không chắc

**`L3A_MOCK_005`**. Khách nói: "Order 68664ce4...: item out of stock and I was charged anyway."

- order-agent `get_order` (`ev_MOCK_aSFDgxCHH5Kdd82qi0e_oF2F4azBN_Y-`): `order_status=unavailable`;
  refund-agent `get_refunds`: không có bản ghi hoàn tiền (`NO_REFUND_RECORD`); order-agent
  `get_order_items` (`ev_MOCK_GaPQ9w4K-SHuBT7t8DN0wWyAg-B3kjgJ`): `items: []`; payment-agent
  `get_payments` (`ev_MOCK_7zlz0DgezF82yftg8f64fqUnkGIT3KjQ`): 1 capture 245,66 BRL; policy-agent
  `get_policy(refund)` (`ev_MOCK_lIEl7Urh2aFepRsGZgjethQIKeMjg0aY`): hoàn toàn bộ số tiền đã capture,
  dòng hoàn theo `order_id`.
- Kết luận: `unavailable_order_paid`, `action_required`, hoàn 245,66 BRL (entity = `order_id`),
  confidence 0,93.
- Chỗ tôi không chắc: **bên chịu trách nhiệm**. Tôi ghi `seller` với `party_id=null` vì hết hàng
  thường do seller, nhưng `items: []` nên không có `seller_id` nào trong evidence, và theo GUIDE
  không được gọi `get_seller` với id đoán. Đáp án có thể là `platform` (sàn đã thu tiền một đơn
  không thể giao) hoặc `unknown`. Tương tự, tôi chưa chắc `refund_lines.entity_id` của nhóm
  `payment_mismatch` nên là `order_id` (tôi chọn) hay `payment_reference`, vì policy `payments`
  không nói rõ như policy `refund`. Cách sửa: nếu scorer cho thấy điểm `semantic` của nhóm này thấp,
  đổi sang `platform` / `payment_reference`; về lâu dài cần policy nêu rõ bên chịu trách nhiệm
  cho từng loại vấn đề thay vì để agent tự suy.

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | Mỗi loại vấn đề có đúng 9–10 case và mỗi case chỉ có một bất thường được tiêm (ví dụ không có đơn vừa trùng capture vừa giao trễ), nên luật "một case một `primary_issue`" của tôi đạt 0 lần verifier hạ cấp trên 100 case. Dữ liệu thật có thể chồng nhiều vấn đề và có trạng thái thanh toán khác `captured` (hoàn một phần, chargeback) mà code chưa xử lý. |
| Lời khiếu nại sinh từ mẫu câu | Khoảng 18 mẫu câu tiếng Anh cố định nên 2 regex (`DELIVERY_HINT`, `PAYMENT_HINT`) đủ để định tuyến 100/100 case mà không cần LLM. Với tin nhắn thật (tiếng Bồ Đào Nha/Việt, mơ hồ, nhắc nhiều đơn), định tuyến bằng regex sẽ chọn sai agent; khi đó cần LLM qua `llm_gateway.py` có rule fallback, và nên gọi cả payment lẫn shipment khi không chắc. |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | Lỗi tiêm là 503 độc lập giữa các lần gọi, nên retry 3 lần giảm xác suất hỏng từ p xuống p³ (0,2 → 0,008) và số đo khớp mô hình này (4 lời gọi hỏng trên 363 ở `fault=0.2`). Sự cố thật thường kéo dài theo thời gian (cả dịch vụ sập vài phút), retry trong vài giây sẽ không cứu được; khi đó số fallback sẽ cao hơn nhiều so với kết quả ở đây, và cần circuit breaker hoặc xếp hàng xử lý lại. |
| Chấm bằng scorer so với đáp án có sẵn | Tôi không thấy đáp án nên các lựa chọn không có trong policy (bên chịu trách nhiệm cho `canceled_order_paid` / `unavailable_order_paid` / `unsupported_claim`, `entity_id` của dòng hoàn thu thừa, `case_status` của `refund_pending`) là phỏng đoán có lý do, có thể lệch đáp án. Điểm scorer cao chỉ nói hệ khớp đáp án của bộ case này, không chứng minh khách thật hài lòng hay quyết định đúng với nhân viên CSKH. |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

- **AI**: Claude Code (model Claude Opus 5.5) trong VS Code: cài môi trường, khám phá dữ liệu qua
  MCP, viết `solve_case` trong `workflow.py` (coordinator, các agent, verifier), chạy thí nghiệm,
  soạn `ARCHITECTURE.md` và báo cáo này. Tôi đã đọc lại và chịu trách nhiệm giải thích mọi dòng
  trong `workflow.py`.
- **Tài liệu**: `README.md`, `docs/GUIDE.md`, `docs/mock-server.md`, `docs/resilience.md`,
  `RUBRIC.md`, `RULES.md`, `contracts/schemas/l3a-output-v2.schema.json`,
  `contracts/scoring/scoring-policy-v2.json`, mã `resilience.py`, `fallback.py`, `cli.py`.
- **Người**: không trao đổi với bạn học về bài này.

## 6. Bonus (nếu làm)

Không làm bài nâng cao (MCP Apps, AG-UI).
