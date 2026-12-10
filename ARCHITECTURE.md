# Architecture Record · Day 24 · Track 3

Thiết kế của `solve_case()` trong [src/student_agent/workflow.py](src/student_agent/workflow.py).
Tài liệu chỉ ghi quyết định kiểm chứng được (tool, decision code, invariant); không ghi prompt
hay nội dung suy luận.

## 1. System overview

```text
inputs/<case_id>.json
   │  (CLI ghi case_received)
   ▼
Coordinator ── đọc referenced_order_ids + gợi ý từ lời khách (regex, không phải evidence)
   │
   ├─► order-agent ── get_order ───────────────┐
   │      found=false ─► insufficient_evidence  │
   │                                            │
   │  order_status ∈ {canceled, unavailable}    │
   ├─► refund-agent ── get_refunds              │
   │      có refund ─► nhánh REFUND             │      ResilientGateway
   │      không có  ─► payment-agent (+ items)  ├────► (idempotency, retry 3 lần,
   │                                            │       timeout 60s) ──► MCP server
   │  lời khách nói về giao hàng               │
   ├─► order-agent (items) ─► shipment-agent    │
   │                                            │
   │  lời khách nói về thanh toán              │
   ├─► order-agent (items) ─► payment-agent     │
   │                                            │
   └─► policy-agent ── get_policy(topic) ───────┘
          │ (+ data_sources khi hai nguồn lệch nhau)
          ▼
   Draft (primary_issue, refund_lines, parties, refs)
          ▼
   Verifier (không gọi tool) ── PASS / DOWNGRADED_<lý do>
          ▼
   outputs/<case_id>.json + traces/trace.jsonl  (CLI ghi case_finalized)
```

Không dùng LLM: lời khiếu nại sinh từ mẫu câu nên regex đủ để định tuyến, và quyết định cuối luôn
dựa trên evidence. `LLM_PROVIDER` để trống.

## 2. Agent ownership

| Actor | Input | Trách nhiệm | Output/handoff |
| --- | --- | --- | --- |
| Coordinator | case input (`case_id`, `referenced_order_ids`, `customer_message`) | Chọn agent theo `order_status` (evidence) và gợi ý từ lời khách; ghép kết quả thành `Draft`; không gọi tool | `task_assigned` tới từng agent; output cuối |
| Order/item (`order-agent`) | `order_id` | `get_order`, `get_order_items`: đơn có tồn tại, trạng thái, item, seller, tổng `price + freight_value` | `ORDER_FOUND` / `ORDER_NOT_FOUND`, `ITEMS_FOUND` |
| Payment (`payment-agent`) | `order_id`, tổng tiền hàng (nếu có) | `get_payments`: cộng các lần `captured`, tìm capture trùng (cùng `authorization_id` + cùng số tiền), so với tiền hàng + ship | `DUPLICATE_CAPTURE` / `OVERCHARGE` / `SPLIT_PAYMENT_VALID` / `SINGLE_PAYMENT_MATCHES` / `UNDERCHARGE` / `PAYMENTS_CAPTURED` / `NO_CAPTURE` |
| Shipment (`shipment-agent`) | `order_id` | `get_shipment`: ngày bàn giao, ngày giao theo hãng, ngày hẹn | `SHIPMENT_FOUND` / `SHIPMENT_NOT_FOUND` |
| Refund (`refund-agent`) | `order_id` | `get_refunds`: có bản ghi hoàn tiền không, trạng thái, hạn `expected_by` | `REFUND_FAILED` / `REFUND_PENDING` / `NO_REFUND_RECORD` |
| Policy (`policy-agent`) | `topic` | `get_policy(topic)` cho `refund`, `refund_sla`, `payments`, `late_delivery`, `data_sources` | `policy_decided` + `POLICY_<TOPIC>_APPLIED` |
| Verifier | output nháp + tập ref đã nhận trong case | Kiểm invariant (mục 6); hạ cấp nếu vi phạm; không gọi tool | `verification_completed` (`PASS` hoặc `DOWNGRADED_<lý do>`) |

Quyền gọi tool được ép trong code: `AGENT_TOOLS` khai báo tool của từng agent, và
`CaseContext.fetch()` raise `PermissionError` nếu một agent gọi tool ngoài phạm vi. Coordinator và
verifier không có mục nào trong `AGENT_TOOLS` nên không gọi được tool nào.

## 3. Giao tiếp giữa các agent

- **Envelope**: mỗi agent là một hàm `async` nhận `CaseContext` (chứa `case`, `gateway`, `trace`
  và tập ref của riêng case đó) cùng tham số nhiệm vụ (`order_id`, `topic`, tổng tiền hàng), và trả
  về dict gồm evidence gốc, dữ liệu đã tính (`captured`, `duplicates`, `refunds`) và một
  `decision code`. Coordinator chỉ đọc dict này.
- **Correlation**: mọi lời gọi tool và mọi trace event đều mang `case_id` của case đang xử lý. Một
  `CaseContext` mới được tạo cho mỗi case; CLI gọi `gateway.forget_case()` sau mỗi case nên cache
  idempotency không bao giờ trả evidence của case khác.
- **Điều kiện handoff**:
  - order-agent `ORDER_NOT_FOUND` → dừng, kết luận `insufficient_evidence` (không gọi agent khác).
  - `order_status` là `canceled`/`unavailable` → refund-agent trước; `NO_REFUND_RECORD` thì mới
    sang payment-agent.
  - đơn đã giao: lời khách có từ về giao hàng (late, never received, arrived, package...) và
    không có từ về tiền → shipment-agent; có từ về tiền (charge, payment, amount, twice...) →
    payment-agent. Không khớp gì → mặc định shipment-agent.
  - shipment-agent thấy `order.order_delivered_customer_date` ≠ `shipment.delivered_at` →
    policy-agent lấy thêm `data_sources`.
- **Timeout và vòng lặp**: luồng là một DAG cố định, mỗi agent được giao việc tối đa một lần cho
  mỗi loại nhiệm vụ, không có vòng lặp hay giao lại. Timeout của từng lời gọi (60 s) và số lần thử
  (3) do `ResilientGateway` quản lý; agent không tự retry.
- **Trace**: chỉ ghi sự kiện quan sát được (`task_assigned`, `tool_result_consumed`, `handoff`,
  `policy_decided`, `verification_completed`) và decision code; không ghi lời khách hay suy luận.

## 4. Evidence lifecycle

1. Agent gọi `ctx.fetch(agent, tool, **args)` → `gateway.call(tool, case_id=..., ...)`.
2. `EvidenceGateway` (có sẵn) kiểm response theo `mcp-evidence-response-v1`; response sai contract
   thành `ValueError` → `GatewayError(invalid_response)`.
3. `fetch` lưu `evidence_ref` vào `received_refs` và `consumed_refs` của case, rồi emit ngay
   `tool_result_consumed` (actor = agent, `tool_name`, `evidence_refs=[ref]`).
4. Khi dựng output, mỗi nhánh chỉ trích các ref **hỗ trợ kết luận** theo bảng trong
   `docs/GUIDE.md` (ví dụ `duplicate_charge`: payments + policy `payments`; `late_delivery_*`:
   order + items + shipment + policy `late_delivery` [+ `data_sources`]). Evidence đã lấy để định
   tuyến nhưng không hỗ trợ kết luận (ví dụ `get_refunds` rỗng ở case huỷ đơn) vẫn có trong trace
   nhưng không có trong `evidence_refs` của output.
5. `found=false` là evidence của sự vắng mặt: case đơn không tồn tại trích dẫn chính ref
   `get_order` đó.
6. Verifier từ chối mọi ref không nằm trong `received_refs` hoặc chưa có `tool_result_consumed`.

## 5. Failure policy

| Failure | Retry? | Fallback | Trace event/code |
| --- | --- | --- | --- |
| MCP timeout / 5xx / 429 | Có: tối đa 3 lần, exponential backoff + jitter, `call_timeout` 60s (`resilience.py`) | Hết lần retry thì `GatewayError(transient)`, case ra `insufficient_evidence` (`fallback.py`) | `verification_completed`, `FALLBACK_TOOL_TRANSIENT` |
| Not found | Không: cache âm theo idempotency key | `try_call` để agent hạ cấp kết luận, hoặc fallback của CLI | `FALLBACK_TOOL_NOT_FOUND` |
| Response sai evidence contract | Không | Fallback, không dùng dữ liệu đó | `FALLBACK_TOOL_INVALID_RESPONSE` |
| LLM lỗi / timeout / JSON hỏng | Failover qua provider kế tiếp, circuit breaker (`llm_gateway.py`) | Rule fallback bắt buộc (bài này không bật LLM, chỉ dùng luật) | Không trace prompt; ghi `provider` vào attributes nếu cần |
| Source conflict (`order.order_delivered_customer_date` ≠ `shipment.delivered_at`) | Không (dữ liệu, không phải lỗi tạm) | Hỏi `get_policy(data_sources)`; dùng nguồn được chỉ định (shipment / carrier tracking); ghi `data_conflicts` với `selected_source="shipment"`, `resolution_code="CARRIER_TRACKING_AUTHORITATIVE"`; confidence giảm 0,05 | `task_assigned` `LOOKUP_POLICY_DATA_SOURCES`, `policy_decided` `POLICY_DATA_SOURCES` |
| Invalid specialist result (tổng refund lệch, ref lạ, `no_action` mà có tiền, `insufficient_evidence` mà tự tin...) | Không | Verifier hạ cấp: `insufficient_evidence` / `needs_investigation`, confidence 0,2, refund 0, `ESCALATE_TO_MANUAL_REVIEW`, chỉ giữ ref đã consumed | `verification_completed`, `DOWNGRADED_<lý do>` |
| Tình huống không có luật (thu thiếu, không có capture, chưa giao xong, không có shipment) | Không | `insufficient_evidence` / `needs_investigation`, confidence 0,3, không hoàn tiền | `handoff` với code tương ứng (`UNDERCHARGE`, `NO_CAPTURE`, `SHIPMENT_NOT_FOUND`) |

Workflow dùng `gateway.call` (không phải `try_call`) cho mọi tool: thiếu bất kỳ evidence bắt buộc
nào thì không thể kết luận đúng luật, nên để CLI ghi fallback `insufficient_evidence` cho cả case
là an toàn hơn đoán tiếp với dữ liệu thiếu.

Kiểm thử offline: `day24 simulate` và `pytest` (xem `docs/resilience.md`).

## 6. Verification invariants

Hàm `verify()` kiểm trước khi chốt; vi phạm đầu tiên thành decision code `DOWNGRADED_<lý do>`:

| Invariant | Mã khi vi phạm |
| --- | --- |
| Schema: output dựng từ một `Draft` duy nhất theo `l3a-output-v2`; CLI kiểm lại schema trước khi ghi | (CLI raise) |
| Money totals: tổng `refund_lines[].amount_brl` = `recommended_refund_brl` (làm tròn 2 chữ số) | `REFUND_TOTAL_MISMATCH` |
| Có ít nhất một evidence ref | `NO_EVIDENCE` |
| Evidence ownership: mọi ref trong output nằm trong `received_refs` của **case này** | `FOREIGN_EVIDENCE_REF` |
| Claim linkage: mọi ref trong output đã có `tool_result_consumed` | `REF_NOT_TRACED` |
| Status/refund: `no_action` thì refund = 0 | `NO_ACTION_WITH_REFUND` |
| Status/action: `action_required` thì có ít nhất một hành động | `ACTION_REQUIRED_WITHOUT_ACTION` |
| Confidence: `insufficient_evidence` thì refund = 0 và confidence ≤ 0,5 | `INSUFFICIENT_EVIDENCE_TOO_CONFIDENT` |
| Confidence bounds trong [0, 1] | `CONFIDENCE_OUT_OF_RANGE` |
| Entity scope: mọi `order_id` trong output thuộc `referenced_order_ids` | `ORDER_OUT_OF_SCOPE` |
| Responsibility: seller chịu trách nhiệm (có id) phải có trong `seller_ids` | `SELLER_NOT_IN_ENTITIES` |

Mức confidence theo nhánh: 0,95 trùng capture; 0,93 huỷ đơn / hết hàng / refund lỗi; 0,92 giao trễ,
thu thừa; 0,9 trả nhiều phần, refund đang chờ; 0,88 khiếu nại không có cơ sở; trừ 0,05 khi có xung
đột nguồn; 0,25–0,3 khi thiếu evidence; 0,2 khi verifier hạ cấp.

## 7. Reproducibility

- Python 3.14 (`.venv`), cài bằng `python -m pip install -e ".[dev]"` theo `pyproject.toml`; không
  dùng LLM (`LLM_PROVIDER` rỗng), không có tham số ngẫu nhiên trong `workflow.py`.
- Các case chạy tuần tự (CLI, concurrency 1); `RetryPolicy` mặc định: 3 lần thử, backoff 0,5 s
  nhân đôi tới 8 s, jitter ±25 %, timeout 60 s mỗi lời gọi. Jitter là nguồn ngẫu nhiên duy nhất
  (chỉ ảnh hưởng thời gian chờ).
- Lệnh: `day24 mock-server [--fault-rate F]` ở một terminal, `day24 run --note "..."`,
  `day24 validate`, `day24 package`, `day24 verify --mssv 2A202603439`.
- Server local 127.0.0.1:8001, không có giới hạn tài nguyên đặc biệt; 100 case chạy trong vài giây
  ở fault 0 và khoảng 1,5 phút ở fault 0,2. Key nằm trong `.env` (không commit).
