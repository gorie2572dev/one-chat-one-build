# Hướng dẫn cài đặt và chạy VNPT AI Track 2 (`1chat1build`)

Repo này đã đóng gói sẵn:
- Mã nguồn harness ở thư mục gốc (`agent.py`, `pyproject.toml`, ...)
- Bộ starter kit `public-100` sạch ở thư mục `kit/` (gồm `track2/`, 6 `tasks/examples/` và 100 `tasks/public/`)
- File mẫu cấu hình môi trường `kit/.env.team.example` (không chứa API key thật)

> **Bảo mật & Thể lệ:**
> - **Không commit** `kit/.env.team` hoặc bất kỳ API key nào lên Git.
> - **Không sửa** `kit/tasks/`, `kit/track2.json`, `kit/CHECKSUMS.json`, `kit/IMAGES.txt`, `kit/RELEASE` (mỗi lượt chạy kiểm checksum; lệch sẽ bị 0 điểm).
> - Nếu chạy trên Windows, hãy chạy toàn bộ các lệnh trong **WSL (Ubuntu)**.

---

## 1. Yêu cầu máy

- **Python** 3.12 trở lên
- **Docker** đã cài và đang chạy (hỗ trợ `docker compose` và `docker buildx`)
- **RAM** tối thiểu 8 GB, **ổ đĩa trống** tối thiểu 30 GB
- Có mạng tới gateway BTC (`https://api.genai.vnpt.vn/llm/v1`) và Docker Hub (để tải 5 image nền ~1,3 GB lần đầu)

---

## 2. Clone repo và tạo môi trường Python

```bash
git clone https://github.com/gorie2572dev/one-chat-one-build.git
cd one-chat-one-build/kit

python3 -m venv .venv
source .venv/bin/activate

pip install .
pip install -e ..
# (Tùy chọn, để dùng Ruff khi sửa code harness)
pip install -e '..[dev]'
```

---

## 3. Tạo file `kit/.env.team`

Từ thư mục `kit/`:

```bash
cp .env.team.example .env.team
```

Sau đó mở `kit/.env.team` và thay `<API_KEY_CUA_DOI>` bằng API key do nhóm gửi riêng:

```env
VNPTAI_API_KEY=<API_KEY_CUA_DOI>
VNPTAI_BASE_URL=https://api.genai.vnpt.vn/llm/v1
VNPTAI_MODELS=vnptai-hackathon-2026/v-swift,vnptai-hackathon-2026/v-flash,vnptai-hackathon-2026/v-pro
```

Kiểm tra `git status` để chắc chắn `.env.team` không bị theo dõi bởi Git.

---

## 4. Kiểm tra máy và gateway (`track2 doctor`)

Đứng tại thư mục `kit/` (đã kích hoạt `.venv`):

```bash
track2 doctor
```

Lệnh này kiểm tra Harbor `0.27.0`, Docker, dung lượng đĩa, tự tải 5 image nền còn thiếu, và xác nhận gateway nhận key + phục vụ đủ 3 model.

---

## 5. Chạy thử task ví dụ (`tasks/examples/`)

Các task trong `tasks/examples/` có sẵn bộ chấm (`tests/`) nên sẽ trả điểm ngay trên máy (`reward: 1.0` là đạt tối đa).

Đứng tại thư mục `kit/`:

```bash
export PYTHONPATH="$(dirname "$PWD")${PYTHONPATH:+:$PYTHONPATH}"

# Chạy lời giải mẫu (oracle) để kiểm tra môi trường
track2 run -p tasks/examples/d2.tra-nhieu-ma.s0004 -a oracle

# Chạy harness của đội (agent:LopAgent)
track2 run -p tasks/examples/d2.tra-nhieu-ma.s0004 \
  --agent-import-path agent:LopAgent
```

Danh sách 6 task ví dụ:
- `d1.tra-cuu-doanh-so.s0001`
- `d2.tra-nhieu-ma.s0004`
- `d3.chuyen-du-lieu-cu.s0004`
- `d4.tong-tien-hoa-don.s0008`
- `d5.xep-lich-phong-van.s0001`
- `d6.huy-doi-don.s0002`

---

## 6. Chạy thử 1 task public

Task trong `tasks/public/` không có bộ chấm nên không có điểm trực tiếp trên máy; kết quả & `trajectory.json` được lưu trong `kit/jobs/<timestamp>/`.

```bash
export PYTHONPATH="$(dirname "$PWD")${PYTHONPATH:+:$PYTHONPATH}"

track2 run -p tasks/public/d1.cap-nhat-gia-hang-loat.s0100 \
  --agent-import-path agent:LopAgent
```

---

## 7. Chạy batch chính thức (100 task public) và đóng gói nộp

> Mỗi mã batch (`b0001`, `b0002`, ...) chỉ dùng một lần. Nếu bị ngắt giữa chừng (treo máy, Ctrl-C), dùng `track2 batch resume`, **không** tạo batch khác để bù.

```bash
export PYTHONPATH="$(dirname "$PWD")${PYTHONPATH:+:$PYTHONPATH}"

# 1. Chạy toàn bộ 100 task public (giảm -n xuống 2 hoặc 1 nếu hay gặp 429 RateLimitError)
track2 batch run --batch-id b0001 --agent-import-path agent:LopAgent -n 2

# 2. Tiếp tục nếu batch bị ngắt giữa chừng
track2 batch resume b0001

# 3. Đóng gói kết quả thành kit/batch_b0001.zip (kiểm tra checksum, trùng lặp, lộ key, < 200 MB)
track2 submit pack b0001
```

---

## 8. Một số lỗi thường gặp

- **`checksum khác bản đã phát`:** Không sửa file trong `kit/tasks/` và không chạy `ruff format` lên `kit/`. Nếu lỡ phát sinh `.DS_Store` hoặc `__pycache__`, `track2` sẽ tự xóa; nếu file nội dung bị đổi, hãy lấy lại đúng bản sạch từ file zip gốc của BTC hoặc từ commit ban đầu trên Git.
- **`429 RateLimitError`:** Quota key Vòng 1 dùng chung cho mọi task chạy song song (`20 RPM / 200.000 TPM`). Giảm `-n` khi chạy batch hoặc kiểm tra chiến lược model trong `agent.py`.
- **`does not support inference connection overrides`:** Giữ nguyên `MODEL_CONNECTION = Terminus2.MODEL_CONNECTION` và `capabilities = AgentCapabilities(base_url=True)` trong `LopAgent`.
- **Module `agent` không tìm thấy:** Kiểm tra đã `export PYTHONPATH="$(dirname "$PWD")${PYTHONPATH:+:$PYTHONPATH}"` khi đứng trong `kit/`.

---

## 9. Lưu ý khi đóng gói Vòng 2 (Private Test)

Khi dựng Docker image nộp Vòng 2, **chỉ copy mã nguồn harness** (`agent.py`, các module phụ của đội, `pyproject.toml`/`requirements.txt`, `submission.json`), **không** copy thư mục `kit/` hay `.env.team` vào `image.tar.gz` hoặc `code.zip`.
