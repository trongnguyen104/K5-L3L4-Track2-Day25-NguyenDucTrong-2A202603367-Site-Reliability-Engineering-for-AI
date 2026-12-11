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
| starter (`results/before/chaos.json`) | _(điền)_ | _(điền)_ | _(điền)_ |
| _(điền)_ | _(điền)_ | _(điền)_ | _(điền)_ |

**B2.** Status được retry và lý do: _(điền)_

**B3.** Đánh đổi `retry-after` với TTFT ở `ratelimit`: _(điền)_

## Phần C: Công bằng giữa tenant và load shedding

**C1.** Cách chọn `tenant_rate_per_s`, `tenant_burst`: _(điền)_

**C2.** 503 sớm so với xếp hàng, số `shop`/`noisy` trước và sau: _(điền)_

**C3.** Token bucket khi có nhiều replica và bản production: _(điền)_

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
