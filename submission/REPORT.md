# Báo cáo Day 25: SRE cho dịch vụ LLM

Họ tên:Nguyễn Đức Trọng · MSSV: 2A202603367 · Máy đo (CPU, số lõi, OS, Python): Intel Core i5-1035G4, 4 cores / 8 threads, Windows 10 64-bit, Python 3.12.10.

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

**D1.** Đầu gối trước và sau, goodput theo offered: 
| Offered load (req/s) | Starter goodput (req/s) | Starter TTFT p95 (ms) | Final goodput (req/s) | Final TTFT p95 (ms) |
|---:|---:|---:|---:|---:|
| 4  | 3.50  | 157   | 3.50  | 172 |
| 8  | 6.33  | 219   | 6.33  | 203 |
| 12 | 11.83 | 422   | 11.33 | 328 |
| 16 | 13.17 | 1,000 | 15.17 | 406 |
| 20 | 5.67  | 1,844 | 14.83 | 438 |
| 24 | 6.50  | 3,500 | 15.33 | 469 |
| 28 | 3.17  | 5,578 | 15.50 | 422 |

Đơn vị goodput: req/s. Cả hai kết quả được lấy từ benchmark thực tế.

**Starter policy**

- Knee point xuất hiện khoảng 12–16 req/s.
- Goodput đạt cực đại 13.17 req/s tại offered load 16 req/s.
- Từ 20 req/s, goodput giảm mạnh còn 5.67 req/s.
- TTFT p95 tăng từ 422 ms tại 12 req/s lên 1,844 ms tại 20 req/s.

**Final policy**

- Goodput tăng đến khoảng 15–16 req/s.
- Từ 16 đến 28 req/s, goodput gần như ổn định trong khoảng 14.83–15.50 req/s.
- TTFT p95 luôn dưới 800 ms, kể cả tại 28 req/s.
- Khi tải vượt capacity, policy từ chối bớt request thay vì để hàng đợi tăng không kiểm soát.

**Lưu ý về `first_step_below_slo_rps`**

- Starter: 16 req/s.
- Final: 12 req/s.

Final vi phạm availability SLO từ 12 req/s vì success rate chỉ còn 95.77%, thấp hơn ngưỡng 99%. Điều này thể hiện trade-off giữa availability và latency khi admission control chủ động từ chối request.

**D2.** Kiểm Little's law:
Provider có 6 decode slots. Giả định thời gian phục vụ trung bình cho response 32 tokens là:

W = 0.12 + 32 × 0.008 = 0.376 giây.

Theo Little's Law, throughput lý thuyết tối đa:

λ_max = 6 / 0.376 ≈ 15.96 req/s.

Benchmark final đo được max_goodput_rps = 15.50 req/s, tương đương khoảng 97.1% capacity lý thuyết. Sai khác nhỏ đến từ overhead của gateway, scheduling và xử lý request.


**D3.** Số replica cho 60 req/s và giả định:

Giả định mỗi provider replica đạt 15.50 req/s và workload có đặc tính tương tự benchmark.

Số provider replicas tối thiểu:

N = ceil(60 / 15.50) = 4 replicas.

Bốn replicas có capacity ước tính 62 req/s, chỉ có headroom nhỏ. Vì vậy, production nên cân nhắc 5 provider replicas để có capacity khoảng 77.5 req/s.

Theo Little's Law, tại 60 req/s và W = 0.376 giây, số request đồng thời cần xử lý khoảng 22.56. Với max_inflight = 12 mỗi gateway replica, cần ít nhất 2 gateway replicas; khuyến nghị 3 để dự phòng tải.

Khi triển khai nhiều gateway replicas, cần dùng Redis hoặc cơ chế quota phân tán để đồng bộ Token Bucket giữa các replicas, tránh quota bị nhân lên theo số instance.

## Phần E: Cảnh báo, runbook, postmortem

**E1.** Ngưỡng và % budget mỗi rule:


**E2.** Runbook cảnh báo page nhanh:
**Mục đích:** Hướng dẫn on-call xác minh và giảm thiểu sự cố khi burn rate vượt 14,4× ở cả cửa sổ 60 phút và 5 phút.

**1. Xác nhận cảnh báo và phạm vi ảnh hưởng**

- Ghi nhận thời điểm page, rule, burn rate và hai cửa sổ đánh giá.
- Kiểm tra availability, error rate, request rate, goodput và HTTP status distribution.
- Xác định sự cố ảnh hưởng toàn hệ thống hay chỉ một tenant/model/provider.
- Không kết luận nguyên nhân chỉ từ burn-rate alert; alert cho biết mức độ tiêu thụ error budget, không tự xác định root cause.

**2. Dashboard và log cần kiểm tra**

Dashboard:
- Availability và tỷ lệ request lỗi theo thời gian.
- HTTP status, đặc biệt 429, 500, 502, 503 và 504.
- TTFT p50/p95/p99, TPOT và goodput.
- Provider latency, timeout, retry amplification và fallback share.
- Circuit breaker state, inflight requests và số request bị load-shed.
- Request rate phân tách theo tenant và model.

Log JSON: lọc theo timestamp và đối chiếu các field có trong record của gateway, tối thiểu gồm `tenant`, `status`, `model`, `attempts`, `ttft_ms`, `fallback` và thông tin lỗi nếu record cung cấp. Dùng request identifier nếu schema log có field này để truy vết một request xuyên suốt gateway/provider. Không giả định field không tồn tại trong schema thực tế.

**3. Giảm thiểu theo thứ tự**

1. Xác định phạm vi: provider outage, lỗi model, gateway saturation hay một tenant tạo tải bất thường.
2. Nếu primary provider/model lỗi nhưng fallback còn hoạt động, bật hoặc ưu tiên fallback đã được kiểm chứng; theo dõi fallback capacity và latency.
3. Nếu một tenant gây noisy-neighbor, siết `tenant_rate_per_s` hoặc `tenant_burst` cho tenant đó; tránh áp quota toàn cục nếu chỉ một tenant có vấn đề.
4. Nếu gateway/provider quá tải, giảm admission/concurrency phù hợp và bật load shedding để bảo vệ latency của request được nhận.
5. Nếu retry làm tăng tải, kiểm tra retry amplification, giới hạn số lần retry và tôn trọng `Retry-After`; không retry lỗi không thể phục hồi như 4xx không retryable.
6. Sau mỗi thay đổi, quan sát availability, goodput, TTFT, status codes và burn rate trước khi thực hiện thay đổi tiếp theo.

**4. Escalate**

Escalate tới service owner/provider owner khi:
- Provider tiếp tục timeout hoặc trả lỗi sau khi đã chuyển fallback.
- Nhiều tenant/model cùng bị ảnh hưởng.
- Fallback cũng quá tải hoặc circuit breaker liên tục mở.
- Burn rate vẫn vượt ngưỡng sau các biện pháp giảm thiểu.
- Cần thay đổi hạ tầng, quota hoặc cấu hình ngoài quyền của on-call.

**5. Điều kiện đóng incident**

Chỉ đóng incident khi nguyên nhân hoặc yếu tố kích hoạt đã được kiểm soát, availability và latency phục hồi, lỗi không tái diễn trong thời gian quan sát, burn rate giảm xuống dưới ngưỡng ở cả hai cửa sổ và action item đã được ghi nhận. Việc hết page không tự động đồng nghĩa incident đã được giải quyết.


**E3.** Postmortem sự cố `fast_burn` (≤ 1 trang): 

**Tóm tắt**

Trong mô phỏng 30 ngày, dịch vụ gặp sự cố `fast_burn` với error ratio 25% trong 60 phút. Rule `page-fast` phát hiện và page sau 34 phút. Đây là sự cố tiêu thụ error budget nhanh, cần phản ứng theo quy trình on-call.

**Tác động**

- Error ratio trong thời gian sự cố: 25%.
- Error budget consumed do bộ mô phỏng báo cáo: 0,0466, tương đương **4,66% error budget**.
- Thời gian phát hiện: 34 phút sau khi sự cố bắt đầu.
- Sự cố kéo dài trong mô phỏng: 60 phút.

Giá trị `budget_consumed` được lấy trực tiếp từ `results/alerts.json`; không thay bằng phép ước lượng từ error ratio vì bộ mô phỏng có cách tính budget riêng.

**Timeline**

| Thời điểm mô phỏng | Sự kiện |
|---|---|
| Phút 7.800 | Sự cố `fast_burn` bắt đầu |
| Phút 7.834 | Rule `page-fast` kích hoạt; on-call được page |
| Phút 7.860 | Kết thúc khoảng sự cố 60 phút theo dữ liệu mô phỏng |

**Nguyên nhân gốc giả định**

Dữ liệu burn replay chỉ cung cấp error ratio, thời lượng và mức budget tiêu thụ; không cung cấp bằng chứng đủ để xác định nguyên nhân kỹ thuật cụ thể. Giả thuyết cần kiểm chứng là provider/model có tỷ lệ lỗi hoặc timeout tăng mạnh, hoặc gateway gặp tình trạng quá tải/retry làm tăng lỗi. Cần đối chiếu log provider, status code, retry attempts, breaker state và fallback share trước khi xác nhận root cause.

**Điều làm tốt**

- Alert dùng đồng thời cửa sổ dài và ngắn, giảm khả năng page do spike ngắn.
- `page-fast` phát hiện được `fast_burn`.
- Bộ rule cuối cùng không page nhầm `blip`; `noise_pages = 0`.
- Có thể đối chiếu burn rate với availability, latency và trạng thái retry/fallback để hỗ trợ điều tra.

**Điều cần cải thiện**

- Giảm độ trễ phát hiện fast burn nếu yêu cầu vận hành cần phản ứng nhanh hơn; trong lần replay này page delay là 34 phút.
- Bổ sung dashboard phân tách lỗi theo tenant, model và provider.
- Ghi nhận rõ request identifier, nguyên nhân lỗi, retry và fallback trong log để truy vết.
- Diễn tập runbook provider outage và xác minh fallback capacity định kỳ.

**Action items**

| Hành động | Chủ sở hữu | Ưu tiên |
|---|---|---|
| Bổ sung dashboard burn rate, availability và lỗi theo tenant/model/provider | SRE | Cao |
| Kiểm tra log provider, timeout, retry amplification và circuit breaker trong sự cố | Backend/AI Platform | Cao |
| Kiểm thử fallback capacity và quy trình chuyển model | AI Platform | Cao |
| Diễn tập runbook và rà soát độ trễ phát hiện alert | SRE/On-call | Trung bình |

Postmortem này không quy trách nhiệm cho cá nhân. Các giả thuyết về nguyên nhân cần được xác minh bằng telemetry trước khi chuyển thành kết luận chính thức.


## Ghi chú dùng AI

Tôi sử dụng AI như một công cụ hỗ trợ trong quá trình thực hiện Lab 25 – Site Reliability Engineering for AI, bao gồm cả 5 phần A–E.

Tôi trực tiếp thực hiện các lệnh trong môi trường lab, kiểm tra mã nguồn, chạy các bài kiểm thử và đối chiếu kết quả thực tế. Những số liệu được đưa vào báo cáo dựa trên output của chương trình, không sử dụng số liệu giả định thay thế cho kết quả đo.