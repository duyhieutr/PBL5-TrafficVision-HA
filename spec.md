# PBL5 · Đặc tả hệ thống giám sát giao thông

Cập nhật 16/12/2026. Tài liệu mô tả hành vi cần giữ khi sửa mã. Trạng thái của các máy phải đo lại tại thời điểm chạy.

## Bắt đầu cho AI

Đọc AGENTS.md nếu có. Kiểm tra thư mục gốc, thay đổi chưa commit và mount của container trước khi sửa. Bản GitHub dùng cấu hình mẫu. Đọc [hướng dẫn triển khai](docs/DEPLOY.md) và [mã Jetson](jetson-edge). Không lấy IP mẫu để cấu hình máy thật. Xem [README](README.md) và [ba sơ đồ tương tác](https://pbl5-giam-sat-giao-thong.deed.page/).

| Máy | Trách nhiệm | Khi gặp lỗi |
|---|---|---|
| 1 · Laptop chính | Web cổng 3000, FastAPI 8000, Mongo API 8002, MongoDB 27017, xử lý Camera 1–2, gửi trạng thái kiểm thử | Kiểm tra web, quyền ghi và luồng hình riêng biệt |
| 2 · Laptop dự phòng | Chạy sẵn cùng ứng dụng, có video trên SSD và nguồn HTTP dự phòng cổng 8080 | Khi nhận IP ảo, kiểm tra Firefox, cả ba camera và khả năng ghi |
| 3 · Jetson Nano | Camera 3 chạy TensorRT và OCR, MongoDB Arbiter bỏ phiếu, không lưu bản sao dữ liệu MongoDB | Kiểm tra mount SD, dịch vụ Edge, đường hầm và Arbiter riêng |

Dùng Docker Compose, Keepalived và MongoDB Replica Set. Không cần K3s. Trước khi dùng SD, kiểm tra bằng `findmnt -rn -M /mnt/sdcard` trên Máy 3. Nếu không có kết quả, dừng để tránh ghi vào eMMC. Không tự sửa thẻ, thay mạng hoặc xóa dữ liệu.

## Hành vi và tiêu chí nghiệm thu

| Tình huống | Kết quả cần quan sát | Điểm vào mã |
|---|---|---|
| Mở /giam-sat | Camera 1–2 ưu tiên file SSD theo URL demo, thiếu file mới thử nguồn HTTP. Hình và danh sách hồ sơ tải độc lập | [LiveMonitor](frontend/src/pages/LiveMonitor.tsx), [local_demo](backend/core/streaming/local_demo.py), [MJPEG](backend/core/streaming/mjpeg.py) |
| Phóng to | FPS và độ trễ nằm cạnh hình. Thời gian phản hồi API không đo tốc độ xử lý AI | [CameraPerformancePanel](frontend/src/components/CameraPerformancePanel.tsx) |
| Bật SAHI | Gộp phát hiện ở vùng xa với toàn ảnh trước khi theo dõi. So sánh cùng đoạn, cấu hình và thiết bị. Muốn kết luận độ chính xác cần nhãn đối chiếu | [SAHI](backend/core/detection/sahi_detector.py) |
| Xe dừng trước vạch hoặc lùi trên cao tốc | Dừng trước vạch chưa đủ kết luận vượt đèn đỏ. Kiểm tra hướng qua vạch và trạng thái đèn. Luật lùi của cam4.avi cần hiệu chỉnh nếu đổi góc | [Vượt vạch](backend/core/violations/crossing.py), [xe lùi](backend/core/violations/reverse.py) |
| Xe đi qua vạch rồi vi phạm nhiều lần | Một hồ sơ cho cùng xe, camera và lượt theo dõi. Lỗi thật đầu tiên thay mục Phát hiện đang chờ. Không thêm lỗi tiếp theo | [Repository](backend/core/violations/repository.py), [Mongo API](mongo-service/main.py) |
| Mở bằng chứng | Laptop có thể ghép OCR nhiều khung và clip trước/sau lỗi. Phát hiện dùng ảnh nhẹ. Jetson gửi ảnh | [Bằng chứng](backend/core/violations/evidence.py) |
| Camera 3 hết video | Dừng ở cuối. Tab mới tham gia lượt hiện tại. F5 khi đang hiện Camera 3 tạo lượt mới dùng chung, giữ lịch sử | [EdgeCamera](frontend/src/components/EdgeCamera.tsx) |
| Dọn hồ sơ | Xác nhận phạm vi chờ duyệt hoặc tất cả. Giữ camera và video nguồn. Hai laptop dùng chung dữ liệu | [Danh sách](frontend/src/pages/Violations.tsx), [Mongo API](mongo-service/main.py) |

**Quy tắc dữ liệu.** `passage` là Phát hiện, tách khỏi thống kê lỗi thật. `status=detected` là chờ duyệt. Nếu nhiều lỗi cùng khung, laptop ưu tiên lùi/ngược chiều → vượt đèn đỏ → quá tốc độ → không đội mũ → Phát hiện. Kiểm thử thêm khi track ID đổi hoặc OCR thiếu vì có thể tách nhầm hồ sơ.

**Camera 3.** Mở web qua VIP hoặc thêm `?edge=1` khi thử ở địa chỉ khác. Trình duyệt dùng đường hầm cục bộ cổng 18093. Jetson gửi sự kiện qua VIP đến Mongo API. Nếu mất đường ghi, kiểm tra pending và event_errors. Hàng đợi RAM có thể mất khi khởi động lại hoặc bỏ sự kiện mới khi đủ 48 mục.

## Đọc kết quả trực tiếp

Trang công khai hiển thị hệ thống của tác giả. Clone repo không tự kết nối tới bảng này. Để tự vận hành bộ gửi, dùng Python 3 có requests và cryptography, Docker với container traffic_backend, khóa riêng Ed25519 dạng PEM ở ~/.config/pbl5/monitor.key và biến PBL5_STATUS_URL trỏ tới dịch vụ HTTPS của bạn. Phía nhận phải xác minh chữ ký X-Signature (Base64) trên nguyên văn JSON, kiểm tra thời điểm và danh sách trạng thái cho phép. Dịch vụ nhận, khóa và cấu hình systemd của bản chạy không đi kèm kho mã.

Trên sơ đồ công khai chọn **Kiểm thử → Chi tiết**. Xanh là PASS, đỏ là FAIL, xám là chưa đo hoặc chưa đủ dữ liệu. Đọc thời điểm cập nhật. Tổng số mục gồm cả phép đo dịch vụ và nhóm kiểm thử, không phải số ca unittest.

- [Bộ kiểm tra Máy 1](backend/tools/live_checks.py) đọc web, /health, /v1/cameras, /v1/violations, /v1/ha và /status của Edge. Sau mỗi vòng nghỉ 10 giây. Trang hỏi lại khoảng 8 giây một lần khi bật kiểm thử. Sau 45 giây thiếu bản tin mới, kết quả cũ hết hiệu lực.
- Thay đổi Python hoặc YAML trong backend kích hoạt [unittest](backend/tests) trong container cô lập mạng. Khi thêm test, đối chiếu GROUPS, ngưỡng số test và nhãn sơ đồ. Frontend và chuyển máy thật cần thử riêng.
- Chỉ gửi trạng thái tổng hợp có chữ ký và thời điểm. Không công khai khóa, URL nội bộ, log, ảnh, biển số hay hồ sơ. Dịch vụ gửi chạy trên Máy 1. Máy 1 mất mạng có thể làm bảng mất cập nhật dù Máy 2 vẫn phục vụ.
- Trên Máy 1 đã cấu hình, kiểm tra bằng `systemctl --user is-active pbl5-live-checks.service`. Lệnh chạy test thủ công tại Máy 1 sau khi xác minh mount là `docker exec traffic_backend python -m unittest discover -s backend/tests`.

## Thử dự phòng có kiểm soát

1. Trên hai laptop xác minh đúng một máy giữ VIP, có một BACKUP, MongoDB có PRIMARY, SECONDARY và ARBITER khỏe. Kiểm tra video SSD và đường hầm Jetson trên từng máy.
2. Khi được phép thử, giữ Máy 2 và 3 hoạt động, ngắt WiFi Máy 1. Trên Máy 2 xác minh VIP, ba camera và quyền ghi PRIMARY. Keepalived chuyển IP và MongoDB bầu PRIMARY độc lập.
3. Ghi một hồ sơ thử, ghi nhận thời gian gián đoạn thực tế. Bật lại WiFi Máy 1, chờ đồng bộ và đọc lại hồ sơ. VIP có thể vẫn ở Máy 2. Chỉ kết luận đạt nếu kiểm tra được cả ghi và đọc lại.

Khi bàn giao, nêu máy đã thử, tệp thay đổi, kết quả và phần chưa kiểm chứng. Không suy ra dự phòng thành công chỉ từ HTTP 200 hoặc test mô phỏng.
