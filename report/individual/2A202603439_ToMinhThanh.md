# Báo cáo Day 24 · Track 3 · Tô Minh Thành · 2A202603439

Fork: https://github.com/thanh211124/K5-L3A-Track3-Day24-ToMinhThanh-2A202603439-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: <điền mã commit>

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Không có lỗi tiêm nên không lời gọi nào phải retry. Lần chạy `dev` (cùng code) có `requests=370`, `server_calls=370`. |
| `fault=0.05` | ≈ 19 (khoảng 10–30) | 0 | Mỗi lần gọi server lỗi với xác suất 0,05, độc lập. Số retry kỳ vọng ≈ 370 × (0,05 + 0,05²) ≈ 19. Một lời gọi chỉ thành fallback khi cả 3 lần thử đều lỗi: 0,05³ = 1,25·10⁻⁴, nhân 370 lời gọi ≈ 0,05 case, nên gần như chắc chắn 0. |
| `fault=0.2` | ≈ 89 (khoảng 70–110) | ≈ 3 (khoảng 0–6) | Số retry kỳ vọng ≈ 370 × (0,2 + 0,2²) ≈ 89. Xác suất một lời gọi hỏng cả 3 lần = 0,2³ = 0,008; 370 × 0,008 ≈ 3 lời gọi hỏng, mỗi lời gọi hỏng kéo cả case về fallback (`gateway.call` raise `GatewayError`). `server_calls` ≈ `requests` + `retries` vì mỗi retry là một lời gọi thật tới server; `requests` giảm nhẹ vì case fallback dừng sớm, bỏ các lời gọi sau. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

<điền đối chiếu>

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.05` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.2` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? <điền>
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? <điền>
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? <điền>

## 2. Naive so với resilient (`day24 simulate`)

<điền bảng kết quả `day24 simulate`>

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó: <điền>

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

### 3.1 Một case `insufficient_evidence`

<điền case_id và phân tích>

### 3.2 Một case có `data_conflicts`

<điền case_id và phân tích>

### 3.3 Một case bạn làm sai hoặc không chắc

<điền case_id, vì sao sai hoặc không chắc, sẽ sửa thế nào>

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | <điền> |
| Lời khiếu nại sinh từ mẫu câu | <điền> |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | <điền> |
| Chấm bằng scorer so với đáp án có sẵn | <điền> |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

<điền>

## 6. Bonus (nếu làm)

<điền: bài nào, thư mục `advanced/...`, cách chạy, ảnh chụp hoặc GIF, test>
