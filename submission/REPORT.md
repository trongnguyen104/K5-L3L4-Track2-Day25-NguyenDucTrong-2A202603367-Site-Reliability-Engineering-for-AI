# Báo cáo Day 25: SRE cho dịch vụ LLM

Họ tên: _(điền)_ · MSSV: _(điền)_ · Máy đo (CPU, số lõi, OS, Python): _(điền)_

Mọi số liệu dẫn kèm đường dẫn tệp trong `results/`.

## Phần A: SLI, SLO và baseline

**A1. SLI đã chọn và lý do tách TTFT/TPOT:**

- Latency SLI: p95 TTFT, đo thời gian từ khi gửi request đến khi nhận token đầu tiên. SLO yêu cầu p95 TTFT ≤ 800 ms.
- Availability SLI: success_rate, đo tỷ lệ request xử lý thành công. SLO yêu cầu availability ≥ 99%.
- Good rate: tỷ lệ request vừa thành công vừa có TTFT đáp ứng SLO.

Không gộp TTFT và TPOT thành một latency vì TTFT phản ánh thời gian chờ token đầu tiên, còn TPOT phản ánh tốc độ sinh các token tiếp theo. Đây là hai khía cạnh khác nhau của trải nghiệm người dùng và hiệu năng inference. Gộp chúng có thể che giấu vấn đề ở một trong hai giai đoạn.

Baseline đạt p95 TTFT = 203 ms, success_rate = 100%, good_rate = 100%, do đó đáp ứng SLO hiện tại.

**A2. p95 TTFT tự tính và so sánh:**

Đọc `baseline.requests.jsonl`, lấy TTFT của từng request và tính percentile 95 bằng NumPy.

- Số request: 137.
- p95 TTFT tự tính: 203.0 ms.
- p95 TTFT trong `baseline.json`: 203.0 ms.
- Kết luận: Hai kết quả khớp nhau, sai lệch 0 ms (với điều kiện sử dụng cùng phương pháp percentile).

**A3. Error budget 30 ngày:**

Với SLO availability = 99%:

- Tổng thời gian 30 ngày: 43.200 phút.
- Error budget: 43.200 × 1% = 432 phút (7 giờ 12 phút).
- Với 300 request/phút, tổng request trong 30 ngày là 12.960.000.
- Số request lỗi được phép: 12.960.000 × 1% = 129.600 request.

Kết luận: Trong 30 ngày, hệ thống có error budget tương đương 432 phút downtime hoặc 129.600 request lỗi, giả sử lưu lượng ổn định 300 request/phút.

## Phần B: Resilience dưới chaos

**B1.** Bảng trước/sau theo từng hook:

| Thay đổi | errors: success / p95 / amp | outage: success / p95 / amp | ratelimit: success / p95 / amp |
|---|---|---|---|
| starter (`results/before/chaos.json`) | 0.7681 / 172 / 1.00 |	0 / — / 1.00 |	0.8519 / 219 / 1.00 |
| is_retryable |	0.7681 / 172 / 1.00	| 0 / — / 1.00 |	0.8519 / 219 / 1.00 |
backoff_delay | 0.7681 / 172 / 1.00	| 0 / — / 1.00 |	0.8519 / 219 / 1.00 |
max_attempts = 3 |	1.0000 / 265 / 1.29 |	0 / — / 3.00 |	0.9136 / 2156 / 1.309 |
Circuit Breaker |	1.0000 / 328 / 1.29 |	0 / — / 0.304 |	0.9136 / 2109 / 1.309 |
Fallback Model |	1.0000 / 344 / 1.29 |	1.0000 / 266 / 1.304 |	0.9753 / 4156 / 1.593 |

Nhận xét:
- is_retryable xác định lỗi nào có thể retry, nhưng chưa tạo ra retry khi max_attempts = 1.
- backoff_delay cũng chưa tác động đến kết quả vì chưa có lần retry thứ hai.
- Tăng max_attempts lên 3 cải thiện khả năng phục hồi lỗi 503, nhưng làm amplification trong outage tăng lên 3.
- Circuit Breaker giảm amplification outage từ 3 xuống 0.304, hạn chế gọi provider đang lỗi.
- Fallback fallback-small giúp outage đạt success rate 100% với amplification 1.304.

**B2.** Status được retry và lý do:
| HTTP status |	Retry? | Lý do |
|---|---|---|
| 408 Request Timeout |	Có | Request timeout có thể chỉ là lỗi tạm thời |
| 429 Too Many Requests	| Có | Có thể thử lại sau thời gian provider yêu cầu |
| 500 Internal Server Error | Có | Lỗi xử lý phía server có thể tạm thời |
| 502 Bad Gateway |Có | Gateway trung gian có thể gặp lỗi tạm thời |
| 503 Service Unavailable |Có | Provider quá tải hoặc tạm ngừng phục vụ |
| 504 Gateway Timeout | Có | Provider hoặc upstream phản hồi quá chậm |
| 400 Bad Request | Không | Request sai cấu trúc hoặc tham số; retry không sửa được lỗi |
| 401 Unauthorized | Không | Lỗi xác thực; cần sửa API key hoặc quyền truy cập |

Retry các lỗi 400 hoặc 401 gây lãng phí request, tăng latency và amplification mà không có khả năng giải quyết nguyên nhân gốc.

**B3.** Đánh đổi `retry-after` với TTFT ở `ratelimit`:
Provider trả về HTTP 429 kèm header Retry-After để chỉ định thời gian cần chờ trước khi gửi lại request.

Policy sử dụng exponential backoff kết hợp full jitter, đồng thời không retry sớm hơn thời gian provider yêu cầu.

Lợi ích:
- Tránh gửi request liên tục khi provider đang giới hạn token.
- Tăng khả năng request thành công sau khi bucket được refill.
- Giảm nguy cơ tạo thêm tải không cần thiết lên provider.
Đánh đổi:
- Thời gian chờ làm tăng TTFT.
- Trong kết quả cuối, ratelimit đạt success rate 97.53%, nhưng p95 TTFT lên tới 4,156 ms, vượt SLO 800 ms.
- Amplification đạt 1.593, khá sát giới hạn 1.6.
Kết luận: Tôn trọng Retry-After giúp cải thiện availability nhưng có thể làm giảm latency SLO. Trong production, cần giới hạn retry budget, timeout và số lần retry; không nên retry vô hạn chỉ để tăng tỷ lệ thành công.

## Phần C: Công bằng giữa tenant và load shedding

**C1.** Cách chọn `tenant_rate_per_s`, `tenant_burst`:
Tôi chọn `tenant_rate_per_s = 5.0` và `tenant_burst = 5`.
Provider có khoảng 6 decode slots và capacity thực nghiệm khoảng 15 req/s. Giới hạn mỗi tenant ở 5 req/s giúp ngăn một tenant chiếm toàn bộ tài nguyên. Burst 5 cho phép tenant gửi một nhóm request ngắn mà không bị từ chối ngay lập tức, trong khi token bucket vẫn kiểm soát tốc độ trung bình dài hạn.

**C2.** 503 sớm so với xếp hàng, số `shop`/`noisy` trước và sau: 
Khi gateway tiếp tục nhận request dù provider đã quá tải, request phải chờ trong hàng đợi, làm tăng TTFT và có thể khiến latency vượt SLO. Load Shedding từ chối sớm bằng HTTP 503 khi concurrency đạt giới hạn hoặc TTFT p95 gần đây vượt 800 ms.

Token Bucket giới hạn riêng từng tenant, tránh noisy neighbor.
| Chỉ số | Trước Token Bucket | Sau Token Bucket | Policy hiện tại |
|---|---|---|---|
Shop good rate | 11.11% |	100% |	100% |
Shop TTFT p95 |	14,266 ms |	282 ms | 203 ms |
Noisy good rate |	5.25% | 18.03% | 17.70% |
Noisy HTTP 429 |	1 |	250 | 251
All good rate |	5.87% |26.69% | 26.39%

Kết quả cho thấy Token Bucket cải thiện đáng kể khả năng phục vụ tenant `shop`. Trong lần benchmark mới nhất, `shop` có good rate 100% và TTFT p95 chỉ 203 ms. Các request vượt quota của `noisy` bị từ chối bằng HTTP 429.

Lưu ý: lần benchmark này không ghi nhận HTTP 503, do đó chưa có bằng chứng Load Shedding được kích hoạt.

**C3.** Token bucket khi có nhiều replica và bản production: 
Token Bucket hiện lưu trạng thái trong RAM của từng gateway replica. Nếu triển khai 3 replicas, mỗi replica có quota 5 req/s, tổng quota thực tế có thể tăng lên khoảng 15 req/s.

Trong production, nên sử dụng Redis với thao tác atomic bằng Lua script để chia sẻ trạng thái token bucket giữa các replicas. Có thể bổ sung quota theo tenant, API key, số lượng token đầu vào/đầu ra và concurrency để kiểm soát chi phí cũng như công bằng tài nguyên.

## Phần D: Capacity, đầu gối, Little's law

**D1.** Đầu gối trước và sau, goodput theo offered: _(điền)_

**D2.** Kiểm Little's law: _(điền)_

**D3.** Số replica cho 60 req/s và giả định: _(điền)_

## Phần E: Cảnh báo, runbook, postmortem

**E1.** Ngưỡng và % budget mỗi rule: _(điền)_

**E2.** Runbook cảnh báo page nhanh: _(điền)_

**E3.** Postmortem sự cố `fast_burn` (≤ 1 trang): _(điền)_

## Ghi chú dùng AI

_(điền)_
