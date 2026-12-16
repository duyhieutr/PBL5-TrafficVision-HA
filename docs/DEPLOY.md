# Vận hành ba máy

## Hệ thống đã cài

Không chạy lại khởi tạo replica set, tạo khóa mới hay thay volume của bản đang dùng. Sau khởi động, kiểm tra mạng riêng, cấu hình tạm trong RAM, thẻ SD và MongoDB trước khi bật AI. Mở web bằng IP ảo trên một trong hai laptop có đường hầm Jetson. Người xem sơ đồ công khai không truy cập được ứng dụng.

**Máy 3** · Kiểm tra trước khi chạy. Nếu thẻ chưa gắn đúng, dừng ở đây. Thư mục trống bên dưới điểm gắn có thể nằm trên eMMC.

```bash
findmnt -rn -M /mnt/sdcard -o TARGET,SOURCE,FSTYPE,OPTIONS
systemctl --user is-active pbl5-edge
curl -fsS --max-time 4 http://127.0.0.1:18093/status
```

**Máy 1 và 2** · Chạy trên từng laptop. Kiểm tra cổng 18093 sau khi tạo đường hầm.

```bash
ip -br -4 addr
systemctl is-active keepalived
docker ps --filter name=traffic_ --format '{{.Names}} {{.Status}}'
docker exec traffic_backend ls -lh /pbl5-video/
curl -fsS --max-time 5 http://127.0.0.1:8000/health
curl -fsS --max-time 5 http://127.0.0.1:8002/health
curl -fsS --max-time 5 http://127.0.0.1:8000/v1/ha
curl -fsS --max-time 5 http://127.0.0.1:18093/status
```

## Dựng bản sao trong mạng thử nghiệm mới

Các địa chỉ TEST-NET trong Git không định tuyến được. Cần mạng riêng thông giữa ba máy, hỗ trợ VRRP và IP ảo, hoặc lớp mạng TAP tương đương. Cấu hình VPN, chứng chỉ, phiên đồ họa và dịch vụ riêng trong RAM không đi kèm. Chặn truy cập từ Internet tới các cổng ứng dụng và cơ sở dữ liệu.

**Máy 1** · Trên bản clone mới, điền biến môi trường theo mạng riêng rồi chạy thử. Thêm `--apply` sau khi xem danh sách và chuyển cùng bản đã cấu hình sang hai máy còn lại. Không commit bản đã điền thông tin riêng.

```bash
python3 infrastructure/configure.py --main "$MAIN_IP" --backup "$BACKUP_IP" --edge "$EDGE_IP" --vip "$VIP" --interfaces "$NIC1" "$NIC2"
```

**Hai laptop** · Cần Docker Compose, NVIDIA Container Toolkit và ba file PT trong backend/models. Tạo .env từ .env.example ở gốc, backend và frontend. Đặt MONGO_PASSWORD dạng hex dài và giống nhau trên hai máy. Đặt VIDEO_DIR tới thư mục chứa lui_xe.avi và demo3.mp4. Dùng cùng một mongo-keyfile hợp lệ cho ba thành viên, chỉ tài khoản mongod được đọc. Các file mẫu không chứa khóa. Nạp dữ liệu riêng theo [danh sách SHA-256](ASSETS.sha256).

```bash
dc=(docker compose -f docker-compose.ha.yml -f docker-compose.gpu.yml -f docker-compose.ssd.yml)
"${dc[@]}" config -q
"${dc[@]}" up -d mongo
```

**Máy 3** · Mẫu infrastructure/arbiter.yml dành cho Docker ARM64 riêng có data-root trên tmpfs. Xác minh Docker context, đường dẫn data-root, khóa ARBITER_KEY và thư mục ARBITER_DATA trên tmpfs trước khi dùng. Không dùng Docker mặc định trên eMMC. Chỉ với daemon RAM đã có image tương thích và Compose, chạy `docker compose -f infrastructure/arbiter.yml up -d --pull never`. Việc gán vai trò trọng tài diễn ra lúc cấu hình replica set. Sau khi tắt nguồn cần nạp lại dữ liệu tạm.

**Máy 1** · Chỉ khi cả ba thành viên hoàn toàn mới, đăng nhập shell bằng `docker exec -it traffic_mongo mongo -u admin --authenticationDatabase admin -p`. Thay HOST1, HOST2, HOST3 bằng địa chỉ riêng tương ứng, rồi khởi tạo đúng một lần.

```javascript
rs.initiate({_id:"rs0",members:[
  {_id:0,host:"HOST1:27017"},
  {_id:1,host:"HOST2:27017"},
  {_id:2,host:"HOST3:27017",arbiterOnly:true}
]})
rs.status().members.map(m=>[m.name,m.stateStr,m.health])
```

**Hai laptop** · Chờ PRIMARY, SECONDARY, ARBITER khỏe rồi chạy `"${dc[@]}" up -d --build` trong cùng terminal. Camera 1 và 2 dùng URL nhận dạng dạng `http://HOST2:8080/cam4.avi` và `http://HOST2:8080/demo3.mp4`. Khi có file SSD, backend đọc file tương ứng. Nếu cần dự phòng HTTP, cấu hình Nginx trên Máy 2 phục vụ hai tên đó. Thêm camera và hiệu chỉnh vạch trong giao diện nếu cơ sở dữ liệu mới.

**Keepalived** · Mẫu infrastructure/keepalived.conf.example cho Máy 1. Máy 2 đổi interface sang NIC2, đảo nguồn và peer, giảm priority xuống 100. Giữ cùng VIP, chọn đúng tiền tố mạng và thay CHANGEIT trên cả hai. Cài check_traffic.sh tại đường dẫn trong mẫu với chủ sở hữu root, quyền 755. Kiểm tra cấu hình bằng keepalived -t trước khi bật. Đặt PBL5_HOST1 và PBL5_HOST2 thành hostname ngắn viết thường rồi chạy `bash backend/tools/install-ha-probe.sh` trên từng laptop. Tự mở Firefox phụ thuộc hook notify_master và phiên đồ họa riêng trên Máy 2, không nằm trong mẫu.

## Camera 3

**Máy 3** · Cần JetPack tương thích TensorRT, PyCUDA, OpenCV, NumPy, FFmpeg, Python 3.6 và 3.8. Thư mục /mnt/sdcard/pbl5-edge chứa best1.engine, classes.json, index.html và jetson.mp4. Engine phụ thuộc GPU và TensorRT. Khi chuyển máy cần kiểm tra tương thích. Đã có mẫu unit pbl5-edge.service. Với SD chỉ đọc, đặt TMPDIR và CUDA_CACHE_PATH ở thư mục RAM có quyền ghi. Không dùng bản Edge cũ trên SD thay cho mã xử lý hồ sơ.

Trên Jetson đã có unit và tài nguyên SD, chép mã trong jetson-edge vào thư mục mới trên tmpfs của người dùng, kèm ocr.onnx và thư mục arm chứa hai wheel. Từ thư mục đó chạy khi không còn hồ sơ đang chờ gửi.

```bash
test "$(findmnt -no FSTYPE -T .)" = tmpfs || exit 1
mkdir -p "$XDG_RUNTIME_DIR/systemd/user/pbl5-edge.service.d"
for f in arm/*.whl; do python3.8 -S -m zipfile -e "$f" packages || exit 1; done
bash activate.sh
```

**Máy 1 và 2** · Mỗi laptop cần đường hầm riêng nếu chưa có dịch vụ tương ứng. Thay USER và HOST3. Giữ terminal mở.

```bash
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:18093:127.0.0.1:18093 USER@HOST3
```

Mở `http://VIP:3000/giam-sat`. Đổi video cần hiệu chỉnh vùng đèn và vạch trong events.py. Hàng đợi ảnh trong RAM mất khi tắt nguồn.

## Kiểm tra chuyển máy

Trước thử nghiệm, xác nhận duy nhất Máy 1 có VIP, cả hai laptop đọc được video và MongoDB đủ ba vai trò. Mở web trên Máy 2, theo dõi `journalctl -fu keepalived` và `docker logs -f --tail 10 traffic_backend`. Ngắt mạng Máy 1 tại chỗ. Đo riêng thời điểm nhận VIP, bầu PRIMARY và ghi được hồ sơ mới. Kiểm tra cả Camera 3. Kết nối lại và xác minh hồ sơ đã đồng bộ. Với nopreempt, VIP có thể vẫn ở Máy 2. Không suy ra khả năng ghi chỉ từ việc web còn mở.
