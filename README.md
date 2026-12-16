# PBL5 · TrafficVision HA

[Đặc tả và kiểm thử trực tiếp](spec.md) · [Kết quả thử nghiệm SAHI](docs/SAHI.md)

Hệ thống giám sát giao thông trên hai laptop và Jetson Nano. Hai laptop chạy cùng ứng dụng Docker Compose. Keepalived chuyển IP ảo khi một máy mất kết nối. MongoDB bầu máy giữ quyền ghi độc lập với quá trình chuyển IP.

**[Xem ba sơ đồ tương tác](https://pbl5-giam-sat-giao-thong.deed.page/)** · [Hướng dẫn ba máy](docs/DEPLOY.md) · [Danh sách tài nguyên và SHA-256](docs/ASSETS.sha256)

| Máy | IP minh họa | Vai trò |
|---|---|---|
| 1 | 192.0.2.11 | Giao diện, FastAPI, YOLO và OCR, MongoDB lưu dữ liệu |
| 2 | 192.0.2.12 | Cùng bộ dịch vụ, sẵn sàng nhận IP ảo, nguồn video HTTP dự phòng |
| 3 | 192.0.2.13 | Jetson Nano chạy TensorRT cho Camera 3, MongoDB Arbiter tham gia bầu chọn |
| IP ảo | 192.0.2.100 | Địa chỉ truy cập trong mạng demo, cổng 3000 |

## Luồng xử lý

- [Camera 1 và 2](https://pbl5-giam-sat-giao-thong.deed.page/#camera) đọc video trên SSD từng laptop. Backend theo dõi xe, kiểm tra hướng di chuyển và vạch dừng, hỗ trợ SAHI, OCR nhiều khung hình và clip bằng chứng.
- [Camera 3](https://pbl5-giam-sat-giao-thong.deed.page/#jetson) chạy một lượt video trên Jetson. Trình duyệt xem hình qua đường hầm SSH. Jetson gửi hồ sơ qua IP ảo. F5 bắt đầu lượt phát mới.
- [Chuyển dự phòng](https://pbl5-giam-sat-giao-thong.deed.page/#du-phong) dùng hai bản sao dữ liệu và một trọng tài. Trọng tài không giữ dữ liệu. Có thể có khoảng gián đoạn khi bầu lại hoặc nối lại video.

Mục “Phát hiện” ghi nhận xe qua vạch. Một lỗi thực có thể thay thế mục này trong cùng hồ sơ chờ duyệt. Cơ chế chống trùng dựa trên lượt phát và theo dõi xe. Cần người kiểm duyệt trước khi kết luận.

## Phạm vi bản công khai

Mã nguồn ngày 16/12/2026. Bản demo dùng Docker Compose, không yêu cầu K3s. Dải 192.0.2.0/24 chỉ để minh họa. Hãy cấu hình mạng riêng theo hướng dẫn. Chỉ triển khai trong mạng tin cậy.

Kho mã không kèm trọng số, video, hồ sơ, mật khẩu, khóa, chứng chỉ hay volume. Cần tài nguyên riêng và mạng đã cấu hình để chạy đủ ba máy. Không chạy Compose từ bản clone song song với hệ thống đang hoạt động vì trùng tên container và cổng.

## Kiểm thử

Trong môi trường Python của backend, chạy `python -m unittest discover -s backend/tests` từ gốc kho. Với NumPy và OpenCV, chạy `python3 jetson-edge/check_replay.py` để thử phát lại bằng dữ liệu giả lập. Trong `frontend`, chạy `npm ci` rồi `npm run build`. Kiểm thử này không thay thế thử nghiệm mất mạng trên thiết bị thật.
