# Ảnh hưởng của SAHI đến phát hiện xe ở xa

Trên video 0522_fs.mp4, khi bật SAHI mỗi 5 khung hình, YOLO phát hiện đúng 39 trong 155 lượt xe ở vùng xa, tăng 6 lượt so với khi tắt. Điểm F1 tăng 5,10 điểm phần trăm. Tốc độ đầu ra giảm 1,10 FPS (4,61%) trên Máy 1.

*Bảng 1. Kết quả phát hiện phương tiện trong vùng xa và tốc độ xuất hình của một luồng*

| Cấu hình | TP | FP | FN | Precision | Recall | F1 | FPS |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A. Tắt SAHI | 33 | 0 | 122 | 100,00% | 21,29% | 35,11% | 23,94 |
| B. Mỗi 5 khung | 39 | 0 | 116 | 100,00% | 25,16% | 40,21% | 22,83 |
| C. Đổi vùng cắt | 44 | 1 | 111 | 97,78% | 28,39% | 44,00% | 22,74 |
| D. Mọi khung | 61 | 2 | 94 | 96,83% | 39,35% | 55,96% | 21,08 |

TP là lượt phát hiện đúng, FP là dự đoán thừa và FN là lượt bỏ sót. Cấu hình B và D dùng vùng cắt gốc. Cấu hình C giữ lịch của B và dịch vùng cắt sang phải, lên trên. Các chênh lệch dùng số chưa làm tròn.

Phép đo ngày 13/12 dùng 40 khung hình, ghép theo IoU từ 0,5, không yêu cầu trùng lớp. Mỗi lượt tham chiếu là một đối tượng trên một khung hình, không phải một xe duy nhất xuyên video. Đây là kết quả trên một video và vùng đánh giá, không đại diện cho độ chính xác kết luận vi phạm hoặc tốc độ Jetson.

[Xem số liệu tổng hợp](comparison.csv)
