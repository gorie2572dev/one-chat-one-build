from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import time
from collections import Counter
from pathlib import Path
from typing import Any

from harbor.agents.base import AgentCapabilities, BaseAgent
from harbor.agents.terminus_2.terminus_2 import Terminus2
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    BadRequestError,
    InternalServerError,
    RateLimitError,
)

TASK_WALL_BUDGET_SEC = 565.0
FINAL_WARNING_SEC = 65.0
MAX_TURNS = 60
MAX_IMAGES_IN_CONTEXT = 2
MAX_BASE64_BYTES = 2_400_000
MAX_TOOL_OUTPUT_CHARS = 14_000
OLD_TOOL_OUTPUT_CHARS = 1_200
MAX_CONTEXT_CHARS = 75_000
KEEP_RECENT_TOOL_MESSAGES = 5
DEFAULT_MAX_RPM = 18

SYSTEM_PROMPT = """Bạn là AI agent tự chủ hoàn thành nhiệm vụ trong container cách ly (Track 2).

NGUYÊN TẮC BẮT BUỘC:
1. Chỉ thao tác qua các công cụ được cung cấp. Không tự đoán đáp án, không bỏ sót file/trang/sheet/dòng/thư.
2. Không sửa hoặc xóa tệp nguồn (ví dụ `/app/files/`, `/app/du_lieu_cu/`). Không đọc/in/lưu giá trị token bí mật (`/app/.gui_token`, `.env`, API key).
3. Với task GUI (`http://gui.local:8000` hoặc `DISPLAY=:99`): CHỈ thao tác bằng ảnh chụp màn hình và chuột/bàn phím (`gui_desktop_*` hoặc `gui_x11_*`). Tuyệt đối không gọi API dữ liệu ẩn ngoài hướng dẫn.
4. Nếu container không có sẵn thư viện Python như `openpyxl`/`python-docx`/`pypdf`, hãy dùng công cụ có sẵn (`pdftotext`, `render_pdf_pages`, `read_image`, `jq`, `curl`) hoặc Python stdlib (`zipfile` + `xml.etree.ElementTree` cho `.xlsx`/`.docx`).
5. Với file `.pdf` có quy chế/bảng/con dấu/chữ ký hoặc hóa đơn viết tay `.png`: dùng `read_image` và `render_pdf_pages` để XEM TRỰC TIẾP ảnh. Khi cần đọc rõ chữ nhỏ, số tiền, ngày bán, dấu đỏ hoặc chữ ký, gọi `read_image` kèm `crop` rộng hơn dòng cần đọc (tool tự phóng to sắc nét vùng crop nhỏ). Đừng đoán chữ/số mờ — nếu chưa chắc chắn hãy crop rộng lại để đọc rõ từng ký tự.
6. TỐI ƯU SỐ LƯỢT: luôn gom việc liệt kê file, lấy dữ liệu web/HTTP, tính toán, cập nhật nhiều mã hàng/bản ghi, và đối chiếu vào **1 script Python** thay vì gọi `curl`/`exec_task` từng dòng riêng lẻ. Không tính nhẩm.
7. Trước khi kết thúc, BẮT BUỘC kiểm tra lại:
   - Mọi file output được yêu cầu trong `/app/output/` tồn tại, đúng tên, đúng encoding UTF-8 và đúng schema JSON/CSV/XLSX.
   - Mọi thao tác trên web app (`shop.local`, `mail.local`, `erp.local`...) hoặc phần mềm GUI đã được lưu/duyệt/từ chối đúng phạm vi.
   - Không vô tình thay đổi bản ghi ngoài phạm vi yêu cầu.
8. Với web app được phép dùng HTTP, đọc action, method, tên trường và lựa chọn trong form thực tế trước khi gửi. Sau khi gửi, đọc lại bản ghi để xác nhận. Nếu đã cập nhật đúng thì bỏ qua khi thử lại. Với GUI, dùng trạng thái hiển thị trên màn hình để xác nhận.
9. Khi đã xác minh được một phần kết quả, lưu tiến độ vào đúng đầu ra nếu đề cho phép. Giữ bảng đối chiếu ngắn theo mã bản ghi/trang để chỉ kiểm tra lại những mục còn thiếu.
10. Chỉ hai ảnh gần nhất còn trong ngữ cảnh. Trước khi chuyển sang ảnh/trang khác, ghi những dữ kiện đã đọc vào observation khi gọi read_image hoặc vào ghi chú làm việc. Dùng tọa độ crop trên ảnh gốc. Kiểm tra quan hệ số học nếu có, rồi chuyển sang ghi kết quả khi đủ dữ kiện.
11. Khi trả lời cuối cùng, tóm tắt ngắn gọn bằng tiếng Việt."""

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "exec_task",
            "description": (
                "Chạy một lệnh shell trong container nhiệm vụ. Dùng để đọc file, chạy script "
                "Python, gọi web app được phép bằng cookie /app/.session, kiểm tra /app/output."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Lệnh bash cần thực thi."},
                    "timeout_sec": {
                        "type": "integer",
                        "description": "Thời gian chờ tối đa (giây, 5-180, mặc định 120).",
                    },
                },
                "required": ["command"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_image",
            "description": (
                "Đọc ảnh trong container (.png, .jpg, .jpeg, .webp, .bmp) và gửi trực tiếp cho "
                "mô hình xem. Hỗ trợ cắt vùng (crop) để phóng to con dấu, chữ ký, hóa đơn viết tay."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Đường dẫn tuyệt đối tới tệp ảnh."},
                    "observation": {
                        "type": "string",
                        "description": "Ghi ngắn gọn thông tin đã đọc từ ảnh trước (trang, mã, giá trị).",
                    },
                    "max_dim": {
                        "type": "integer",
                        "description": "Cạnh lớn nhất sau resize (320-1600, mặc định 1280).",
                    },
                    "crop": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "minItems": 4,
                        "maxItems": 4,
                        "description": "Vùng cắt pixel [x1, y1, x2, y2] trên ảnh gốc.",
                    },
                },
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "render_pdf_pages",
            "description": (
                "Trích văn bản PDF (pdftotext) và/hoặc render các trang PDF thành ảnh PNG "
                "(pdftoppm) để xem trực tiếp bảng biểu, con dấu, chữ ký, PDF scan. "
                "Tối đa 4 trang mỗi lần gọi."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Đường dẫn tới tệp PDF."},
                    "pages": {
                        "type": "string",
                        "description": "Trang cần render (1-indexed), ví dụ '1', '1-3', '2,4'. Mặc định '1-2'.",
                    },
                    "dpi": {
                        "type": "integer",
                        "description": "Độ phân giải render (90-220, mặc định 140).",
                    },
                    "include_text": {
                        "type": "boolean",
                        "description": "Có trích xuất toàn bộ văn bản PDF kèm theo không (mặc định true).",
                    },
                    "max_dim": {
                        "type": "integer",
                        "description": "Cạnh lớn nhất ảnh mỗi trang (600-1600, mặc định 1280).",
                    },
                },
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gui_desktop_screenshot",
            "description": (
                "Chụp màn hình desktop ảo qua http://gui.local:8000/v1/screenshot "
                "(tự đọc Bearer token từ /app/.gui_token, không lộ token). "
                "Mặc định giữ nguyên 1280x720 để tọa độ click chính xác 1:1."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "max_dim": {
                        "type": "integer",
                        "description": "Cạnh lớn nhất (mặc định 1280 để giữ nguyên tỷ lệ).",
                    },
                    "crop": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "minItems": 4,
                        "maxItems": 4,
                        "description": "Vùng cắt pixel [x1, y1, x2, y2] để đọc kỹ chữ nhỏ/con dấu.",
                    },
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gui_desktop_action",
            "description": (
                "Gửi một hoặc nhiều thao tác chuột/bàn phím tới http://gui.local:8000/v1/action "
                "(click, double_click, drag, type, key, scroll, wait) và tùy chọn chụp lại màn hình. "
                "Hỗ trợ gõ trực tiếp UTF-8 tiếng Việt."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "object",
                        "description": "Một đối tượng JSON action theo API /v1/action của desktop.",
                    },
                    "actions": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "Danh sách nhiều action JSON thực thi tuần tự trong 1 lượt.",
                    },
                    "wait_after": {
                        "type": "number",
                        "description": "Số giây chờ sau action trước khi chụp màn hình (0-5, mặc định 0.6).",
                    },
                    "take_screenshot": {
                        "type": "boolean",
                        "description": "Tự chụp màn hình sau khi thao tác xong (mặc định true).",
                    },
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gui_x11_screenshot",
            "description": (
                "Chụp màn hình ảo X11 (mặc định DISPLAY=:99, 1280x800) bằng ImageMagick `import` "
                "và gửi ảnh trực tiếp cho mô hình."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "display": {"type": "string", "description": "X11 display, mặc định ':99'."},
                    "max_dim": {
                        "type": "integer",
                        "description": "Cạnh lớn nhất (mặc định 1280 để giữ tọa độ 1:1).",
                    },
                    "crop": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "minItems": 4,
                        "maxItems": 4,
                        "description": "Vùng cắt pixel [x1, y1, x2, y2] để phóng to chi tiết.",
                    },
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gui_x11_action",
            "description": (
                "Thực hiện chuỗi thao tác chuột/bàn phím trên X11 bằng `xdotool` "
                "(type hỗ trợ UTF-8 tiếng Việt). Các kiểu action: "
                "click/double_click/right_click {x, y}, move {x, y}, drag {x1, y1, x2, y2}, "
                "type {text}, key {key}, scroll {x, y, direction: 'up'|'down', amount}, wait {seconds}."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "actions": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "type": {
                                    "type": "string",
                                    "enum": [
                                        "click",
                                        "double_click",
                                        "right_click",
                                        "move",
                                        "drag",
                                        "type",
                                        "key",
                                        "scroll",
                                        "wait",
                                    ],
                                },
                                **{
                                    key: {"type": "integer"}
                                    for key in ("x", "y", "x1", "y1", "x2", "y2", "amount")
                                },
                                **{key: {"type": "string"} for key in ("text", "key", "direction")},
                                "seconds": {"type": "number"},
                            },
                            "required": ["type"],
                        },
                        "description": "Danh sách thao tác X11 thực thi tuần tự.",
                    },
                    "display": {"type": "string", "description": "X11 display, mặc định ':99'."},
                    "wait_after": {
                        "type": "number",
                        "description": "Số giây chờ trước khi chụp màn hình (0-5, mặc định 0.6).",
                    },
                    "take_screenshot": {
                        "type": "boolean",
                        "description": "Tự chụp màn hình sau khi thao tác xong (mặc định true).",
                    },
                },
                "required": ["actions"],
                "additionalProperties": False,
            },
        },
    },
]

_CHECK_OUTPUT_SCRIPT = r"""
import json, sys, zipfile
from pathlib import Path

problems = []
for name in sys.argv[1:]:
    path = Path(name)
    try:
        if not path.is_file():
            raise ValueError("missing file")
        if path.suffix.lower() == ".json":
            json.loads(path.read_text(encoding="utf-8-sig"))
        elif path.suffix.lower() == ".xlsx":
            with zipfile.ZipFile(path) as book:
                if "xl/workbook.xml" not in book.namelist():
                    raise ValueError("missing workbook")
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        problems.append(f"{name}: {exc}")
print("\n".join(problems))
sys.exit(bool(problems))
"""

_IMAGE_PREP_SCRIPT = r"""
import base64, json, os, shutil, subprocess, sys, tempfile

src, max_dim, crop_raw, out_tag = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
if not os.path.isfile(src):
    print(json.dumps({"ok": False, "error": f"File not found: {src}"}))
    sys.exit(0)

def get_dim(path):
    if shutil.which("identify"):
        p = subprocess.run(["identify", "-format", "%w %h", f"{path}[0]"], capture_output=True, text=True)
        if p.returncode == 0 and p.stdout.strip():
            parts = p.stdout.strip().split()
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                return int(parts[0]), int(parts[1])
    return None, None

with open(src, "rb") as stream:
    header = stream.read(16)
if header.startswith(b"%PDF-"):
    print("IMG_JSON_BEGIN")
    print(json.dumps({"ok": False, "error": "PDF document: call render_pdf_pages with the required page numbers."}))
    sys.exit(0)

orig_w, orig_h = get_dim(src)
work = src
mime = "image/png"
lower = src.lower()
if lower.endswith((".jpg", ".jpeg")):
    mime = "image/jpeg"
elif lower.endswith(".webp"):
    mime = "image/webp"
elif lower.endswith(".bmp"):
    mime = "image/bmp"

tmp_files = []
try:
    crop_info = None
    if shutil.which("convert"):
        crop = json.loads(crop_raw) if crop_raw else None
        need_crop = isinstance(crop, list) and len(crop) == 4
        need_resize = bool(orig_w and orig_h and max(orig_w, orig_h) > max_dim)
        if need_crop or need_resize or mime not in ("image/png", "image/jpeg"):
            out_path = os.path.join(tempfile.gettempdir(), f"agy_img_{out_tag}.png")
            tmp_files.append(out_path)
            cmd = ["convert", f"{src}[0]"]
            if need_crop:
                x1, y1, x2, y2 = [int(v) for v in crop]
                if orig_w and orig_h:
                    x1 = max(0, min(x1, orig_w - 1))
                    y1 = max(0, min(y1, orig_h - 1))
                    x2 = max(x1 + 1, min(x2, orig_w))
                    y2 = max(y1 + 1, min(y2, orig_h))
                w, h = max(1, x2 - x1), max(1, y2 - y1)
                cmd += ["-crop", f"{w}x{h}+{x1}+{y1}", "+repage"]
                crop_info = [x1, y1, x2, y2]
                if max(w, h) < 900:
                    scale = min(300, max(150, int(1100 * 100 / max(w, h))))
                    cmd += ["-filter", "Lanczos", "-resize", f"{scale}%", "-unsharp", "0x0.7+1.0+0.02"]
                else:
                    cmd += ["-resize", f"{max_dim}x{max_dim}>"]
            else:
                cmd += ["-resize", f"{max_dim}x{max_dim}>"]
            cmd.append(out_path)
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode == 0 and os.path.isfile(out_path):
                work = out_path
                mime = "image/png"
        if os.path.getsize(work) > 1_600_000:
            jpg_path = os.path.join(tempfile.gettempdir(), f"agy_img_{out_tag}.jpg")
            tmp_files.append(jpg_path)
            r = subprocess.run(
                ["convert", work, "-background", "white", "-alpha", "remove", "-quality", "86", jpg_path],
                capture_output=True,
                text=True,
            )
            if r.returncode == 0 and os.path.isfile(jpg_path) and os.path.getsize(jpg_path) < os.path.getsize(work):
                work = jpg_path
                mime = "image/jpeg"
    out_w, out_h = get_dim(work)
    raw = open(work, "rb").read()
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif raw.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    elif raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        mime = "image/webp"
    else:
        print("IMG_JSON_BEGIN")
        print(json.dumps({"ok": False, "error": "Expected PNG, JPEG or WebP. Render or convert the source first."}))
        sys.exit(0)
    print("IMG_JSON_BEGIN")
    print(json.dumps({
        "ok": True,
        "mime": mime,
        "bytes": len(raw),
        "orig_size": [orig_w, orig_h],
        "sent_size": [out_w, out_h],
        "crop": crop_info,
        "b64": base64.b64encode(raw).decode("ascii"),
    }))
finally:
    for f in tmp_files:
        try:
            os.unlink(f)
        except OSError:
            pass
"""

_GUI_DESKTOP_ACTION_SCRIPT = r"""
import json, os, sys, time, urllib.error, urllib.request

payload_raw = sys.argv[1]
payload = json.loads(payload_raw)
token_path = "/app/.gui_token"
if not os.path.isfile(token_path):
    print(json.dumps({"ok": False, "error": "Missing /app/.gui_token"}))
    sys.exit(0)
token = open(token_path, encoding="utf-8").read().strip()
actions = payload.get("actions") or []
results = []
for idx, act in enumerate(actions):
    data = json.dumps(act, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        "http://gui.local:8000/v1/action",
        data=data,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read(2000).decode("utf-8", errors="replace")
            results.append({"index": idx, "status": resp.status, "body": body})
    except urllib.error.HTTPError as exc:
        body = exc.read(2000).decode("utf-8", errors="replace")
        results.append({"index": idx, "status": exc.code, "error": body})
        break
    except Exception as exc:
        results.append({"index": idx, "error": str(exc)})
        break
wait_after = max(0.0, min(5.0, float(payload.get("wait_after", 0.6))))
if wait_after > 0:
    time.sleep(wait_after)
print(json.dumps({"ok": all("error" not in r for r in results), "results": results}, ensure_ascii=False))
"""

_GUI_DESKTOP_SHOT_SCRIPT = r"""
import json, os, sys, urllib.error, urllib.request

out_path = sys.argv[1]
token_path = "/app/.gui_token"
if not os.path.isfile(token_path):
    print(json.dumps({"ok": False, "error": "Missing /app/.gui_token"}))
    sys.exit(0)
token = open(token_path, encoding="utf-8").read().strip()
req = urllib.request.Request(
    "http://gui.local:8000/v1/screenshot",
    headers={"Authorization": f"Bearer {token}"},
    method="GET",
)
try:
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = resp.read()
        with open(out_path, "wb") as f:
            f.write(data)
        print(json.dumps({"ok": True, "path": out_path, "bytes": len(data)}))
except urllib.error.HTTPError as exc:
    print(json.dumps({"ok": False, "status": exc.code, "error": exc.read(1000).decode("utf-8", errors="replace")}))
except Exception as exc:
    print(json.dumps({"ok": False, "error": str(exc)}))
"""

_GUI_X11_ACTION_SCRIPT = r"""
import json, os, shutil, subprocess, sys, time

if not shutil.which("xdotool"):
    print(json.dumps({"ok": False, "error": "xdotool not installed in container"}))
    sys.exit(0)

payload = json.loads(sys.argv[1])
display = payload.get("display") or ":99"
env = {**os.environ, "DISPLAY": display, "LC_ALL": "C.UTF-8", "LANG": "C.UTF-8"}
results = []

def run(cmd):
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=20)
    return {"cmd": cmd[0], "rc": p.returncode, "stderr": p.stderr[:400]}

for idx, act in enumerate(payload.get("actions") or []):
    kind = str(act.get("type") or act.get("action") or act.get("kind") or "").lower().strip()
    try:
        if kind in ("click", "left_click"):
            x, y = int(act["x"]), int(act["y"])
            res = run(["xdotool", "mousemove", str(x), str(y), "click", "1"])
        elif kind == "double_click":
            x, y = int(act["x"]), int(act["y"])
            res = run(["xdotool", "mousemove", str(x), str(y), "click", "--repeat", "2", "--delay", "80", "1"])
        elif kind == "right_click":
            x, y = int(act["x"]), int(act["y"])
            res = run(["xdotool", "mousemove", str(x), str(y), "click", "3"])
        elif kind in ("move", "mousemove"):
            x, y = int(act["x"]), int(act["y"])
            res = run(["xdotool", "mousemove", str(x), str(y)])
        elif kind == "drag":
            x1, y1, x2, y2 = int(act["x1"]), int(act["y1"]), int(act["x2"]), int(act["y2"])
            res = run(["xdotool", "mousemove", str(x1), str(y1), "mousedown", "1", "mousemove", str(x2), str(y2), "mouseup", "1"])
        elif kind == "type":
            text = str(act.get("text", ""))
            res = run(["xdotool", "type", "--clearmodifiers", "--delay", "12", "--", text])
        elif kind == "key":
            key_name = str(act.get("key", ""))
            mapping = {
                "enter": "Return", "return": "Return", "tab": "Tab", "esc": "Escape",
                "escape": "Escape", "backspace": "BackSpace", "delete": "Delete",
                "space": "space", "up": "Up", "down": "Down", "left": "Left", "right": "Right",
                "ctrl+a": "ctrl+a", "ctrl+c": "ctrl+c", "ctrl+v": "ctrl+v", "ctrl+z": "ctrl+z",
                "ctrl+s": "ctrl+s", "ctrl+w": "ctrl+w", "ctrl+l": "ctrl+l", "ctrl+f": "ctrl+f",
            }
            xk = mapping.get(key_name.lower(), key_name)
            res = run(["xdotool", "key", "--clearmodifiers", xk])
        elif kind == "scroll":
            x, y = int(act.get("x", 640)), int(act.get("y", 400))
            direction = str(act.get("direction", "down")).lower()
            btn = "4" if direction == "up" else "5"
            amount = max(1, min(15, int(act.get("amount", 4))))
            res = run(["xdotool", "mousemove", str(x), str(y), "click", "--repeat", str(amount), "--delay", "40", btn])
        elif kind == "wait":
            secs = max(0.0, min(10.0, float(act.get("seconds", 1.0))))
            time.sleep(secs)
            res = {"cmd": "wait", "rc": 0, "seconds": secs}
        else:
            res = {"cmd": kind, "rc": 1, "error": f"Unsupported X11 action type: {kind}"}
    except Exception as exc:
        res = {"cmd": kind, "rc": 1, "error": str(exc)}
    results.append({"index": idx, "kind": kind, **res})
    if res.get("rc", 0) != 0:
        break

wait_after = max(0.0, min(5.0, float(payload.get("wait_after", 0.6))))
if wait_after > 0:
    time.sleep(wait_after)
print(json.dumps({"ok": all(r.get("rc", 0) == 0 for r in results), "results": results}, ensure_ascii=False))
"""


class _SharedRateLimiter:
    """Process-wide async sliding-window RPM limiter to avoid bursting into HTTP 429."""

    def __init__(self, max_rpm: int = DEFAULT_MAX_RPM) -> None:
        self.max_rpm = max(1, max_rpm)
        self._timestamps: list[float] = []
        self._lock: asyncio.Lock | None = None
        self._lock_loop: asyncio.AbstractEventLoop | None = None

    def _get_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock = asyncio.Lock()
            self._lock_loop = loop
        return self._lock

    async def acquire(self, max_wait_sec: float = 30.0) -> None:
        lock = self._get_lock()
        waited = 0.0
        while True:
            async with lock:
                now = time.monotonic()
                cutoff = now - 60.0
                self._timestamps = [t for t in self._timestamps if t > cutoff]
                if len(self._timestamps) < self.max_rpm:
                    self._timestamps.append(now)
                    return
                sleep_for = max(0.25, self._timestamps[0] + 60.0 - now + 0.15)
            remaining_wait = max_wait_sec - waited
            if remaining_wait <= 0:
                return
            actual_sleep = min(sleep_for, remaining_wait)
            await asyncio.sleep(actual_sleep)
            waited += actual_sleep


_RPM_LIMITER = _SharedRateLimiter(
    max_rpm=int(os.environ.get("VNPTAI_MAX_RPM", str(DEFAULT_MAX_RPM)) or DEFAULT_MAX_RPM)
)


def select_tools_for_instruction(instruction: str) -> list[dict[str, Any]]:
    """Expose GUI tools only when the task instruction actually requires desktop/X11 GUI."""
    low = instruction.lower()
    use_desktop = any(
        kw in low
        for kw in ("gui.local", ".gui_token", "/v1/screenshot", "/v1/action", "desktop ảo")
    )
    use_x11 = any(
        kw in low for kw in ("display=:99", "xdotool", "import -window", "màn hình ảo", "xvfb")
    )
    allowed = {"exec_task", "read_image", "render_pdf_pages"}
    if use_desktop:
        allowed.update({"gui_desktop_screenshot", "gui_desktop_action"})
    if use_x11:
        allowed.update({"gui_x11_screenshot", "gui_x11_action"})
    return [t for t in TOOLS if t["function"]["name"] in allowed]


def smart_truncate(text: str, limit: int = MAX_TOOL_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    head = int(limit * 0.6)
    tail = limit - head - 80
    omitted = len(text) - head - max(0, tail)
    suffix = text[-tail:] if tail > 0 else ""
    return f"{text[:head]}\n\n... [{omitted} chars omitted] ...\n\n{suffix}"


def redact_secrets(text: str, secrets: list[str]) -> str:
    out = text
    for secret in secrets:
        if secret and len(secret) >= 8 and secret in out:
            out = out.replace(secret, "[REDACTED]")
    return out


def parse_page_spec(spec: str, max_pages: int = 4) -> list[int]:
    pages: list[int] = []
    for chunk in (spec or "1-2").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "-" in chunk:
            parts = chunk.split("-", 1)
            if parts[0].strip().isdigit() and parts[1].strip().isdigit():
                start, end = int(parts[0]), int(parts[1])
                if start > end:
                    start, end = end, start
                for page in range(max(1, start), max(1, end) + 1):
                    if page not in pages:
                        pages.append(page)
        elif chunk.isdigit():
            page = int(chunk)
            if page >= 1 and page not in pages:
                pages.append(page)
        if len(pages) >= max_pages:
            break
    return pages[:max_pages] or [1]


def resolve_models(raw_models: str) -> dict[str, str]:
    models: dict[str, str] = {}
    for entry in raw_models.split(","):
        name = entry.strip()
        if not name:
            continue
        suffix = name.rsplit("/", 1)[-1].strip()
        models[suffix] = name
    return models


def sanitize_messages_for_trajectory(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, list):
            new_parts = []
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    url = str((part.get("image_url") or {}).get("url") or "")
                    new_parts.append(
                        {
                            "type": "image_url_omitted",
                            "approx_bytes": len(url) * 3 // 4 if url.startswith("data:") else 0,
                        }
                    )
                else:
                    new_parts.append(part)
            cleaned.append({**msg, "content": new_parts})
        else:
            cleaned.append(msg)
    return cleaned


def build_model_messages(
    messages: list[dict[str, Any]],
    *,
    max_images: int = MAX_IMAGES_IN_CONTEXT,
    old_tool_limit: int = OLD_TOOL_OUTPUT_CHARS,
    keep_recent_tools: int = KEEP_RECENT_TOOL_MESSAGES,
) -> list[dict[str, Any]]:
    """Return a context-budgeted copy of messages keeping only recent images and full recent tool outputs."""
    image_positions: list[tuple[int, int]] = []
    tool_indices: list[int] = []
    for i, msg in enumerate(messages):
        if msg.get("role") == "tool":
            tool_indices.append(i)
        content = msg.get("content")
        if isinstance(content, list):
            for j, part in enumerate(content):
                if isinstance(part, dict) and part.get("type") == "image_url":
                    image_positions.append((i, j))

    keep_images = set(image_positions[-max_images:]) if max_images > 0 else set()
    recent_tools = set(tool_indices[-keep_recent_tools:]) if keep_recent_tools > 0 else set()

    result: list[dict[str, Any]] = []
    for i, msg in enumerate(messages):
        role = msg.get("role")
        content = msg.get("content")
        if role == "tool" and i not in recent_tools and isinstance(content, str):
            result.append({**msg, "content": smart_truncate(content, old_tool_limit)})
        elif isinstance(content, list):
            new_parts = []
            for j, part in enumerate(content):
                if isinstance(part, dict) and part.get("type") == "image_url":
                    if (i, j) in keep_images:
                        new_parts.append(part)
                    else:
                        new_parts.append(
                            {"type": "text", "text": "[previous image omitted to save context]"}
                        )
                else:
                    new_parts.append(part)
            result.append({**msg, "content": new_parts})
        else:
            result.append(msg)
    return result


def estimate_text_chars(messages: list[dict[str, Any]]) -> int:
    total = 0
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            total += len(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    total += len(str(part.get("text") or ""))
                elif isinstance(part, dict) and part.get("type") == "image_url":
                    total += 4000
        tcs = msg.get("tool_calls")
        if tcs:
            total += len(json.dumps(tcs, ensure_ascii=False))
    return total


def extract_retry_after(exc: Exception) -> float | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) or {}
    val = headers.get("retry-after") or headers.get("Retry-After")
    if val is None:
        return None
    try:
        return max(1.0, min(65.0, float(val)))
    except (TypeError, ValueError):
        return None


def _is_context_error(text: str) -> bool:
    low = text.lower()
    return any(
        needle in low
        for needle in (
            "context",
            "maximum",
            "too many tokens",
            "token limit",
            "too large",
            "payload",
        )
    )


def _is_param_error(text: str) -> bool:
    low = text.lower()
    return any(
        needle in low
        for needle in (
            "reasoning_effort",
            "chat_template_kwargs",
            "enable_thinking",
            "parallel_tool_calls",
            "unrecognized",
            "unexpected keyword",
            "extra_body",
            "unsupported parameter",
            "invalid parameter",
        )
    )


class LopAgent(BaseAgent):
    """VNPT Track 2 multimodal harness with Vision, PDF/GUI tools, and smart model routing."""

    MODEL_CONNECTION = Terminus2.MODEL_CONNECTION
    capabilities = AgentCapabilities(base_url=True)

    @staticmethod
    def name() -> str:
        return "vnpt-track2-team-harness"

    def version(self) -> str:
        return "0.3.0"

    async def setup(self, environment: BaseEnvironment) -> None:
        return

    async def run(
        self, instruction: str, environment: BaseEnvironment, context: AgentContext
    ) -> None:
        raw_models = os.environ.get("VNPTAI_MODELS", "")
        model_map = resolve_models(raw_models)
        if not model_map:
            raise RuntimeError("VNPTAI_MODELS is empty")

        active_tools = select_tools_for_instruction(instruction)
        active_tool_names = {t["function"]["name"] for t in active_tools}

        secrets = [self.model_connection.api_key or "", os.environ.get("VNPTAI_API_KEY", "")]
        client = AsyncOpenAI(
            base_url=self.model_connection.resolved_base_url,
            api_key=self.model_connection.api_key,
            timeout=95,
            max_retries=0,
        )

        logs_dir = Path(self.logs_dir)
        logs_dir.mkdir(parents=True, exist_ok=True)
        trajectory_path = logs_dir / "trajectory.json"
        trajectory: list[dict[str, Any]] = []

        start_ts = time.monotonic()
        deadline = start_ts + TASK_WALL_BUDGET_SEC

        cooldown_until: dict[str, float] = {}
        rate_limit_hits: dict[str, int] = {}
        unsupported_params: dict[str, set[str]] = {}
        img_counter = 0
        final_warning_sent = False
        has_written_output = False
        last_saw_image = False
        stuck_mode = False
        length_continuations = 0
        output_checks_failed = 0
        # Only check literal file paths named by the task, never placeholders or examples of globs.
        output_files = sorted(
            set(re.findall(r"`(/app/output/(?:[\w-]+/)*[\w.-]+\.[\w]+)`", instruction))
        )
        invalid_tool_calls = 0
        recent_call_sigs: list[str] = []
        recent_errors = 0

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": instruction},
        ]

        def remaining_sec() -> float:
            return deadline - time.monotonic()

        def model_candidates(prefer_strong: bool) -> list[str]:
            order = (
                ("v-pro", "v-swift", "v-flash")
                if prefer_strong
                else ("v-swift", "v-flash", "v-pro")
            )
            found: list[str] = []
            for key in order:
                if key in model_map and key not in found:
                    found.append(key)
            for key in model_map:
                if key not in found:
                    found.append(key)
            return found

        async def run_shell(command: str, timeout_sec: int = 120) -> tuple[int | None, str, str]:
            budget = int(max(5, min(timeout_sec, remaining_sec() - 15)))
            try:
                result = await environment.exec(command=command, timeout_sec=budget)
            except RuntimeError as exc:
                if "Command timed out after" not in str(exc):
                    raise
                return None, "", f"ERROR: {exc}. Retry with a smaller or faster command."
            stdout = redact_secrets(str(getattr(result, "stdout", "")), secrets)
            stderr = redact_secrets(str(getattr(result, "stderr", "")), secrets)
            code = getattr(result, "return_code", getattr(result, "exit_code", None))
            return code, stdout, stderr

        async def prepare_image(
            path: str, max_dim: int = 1280, crop: list[int] | None = None
        ) -> tuple[str, dict[str, Any] | None]:
            nonlocal img_counter
            img_counter += 1
            safe_dim = max(320, min(1600, int(max_dim)))
            crop_arg = json.dumps(crop) if crop else ""
            cmd = (
                f"python3 -c {shlex.quote(_IMAGE_PREP_SCRIPT)} "
                f"{shlex.quote(path)} {safe_dim} {shlex.quote(crop_arg)} {img_counter}"
            )
            code, stdout, stderr = await run_shell(cmd, timeout_sec=60)
            if code != 0 or "IMG_JSON_BEGIN" not in stdout:
                return f"ERROR preparing image {path}: exit={code} {stderr or stdout}"[:1200], None
            raw_json = stdout.split("IMG_JSON_BEGIN", 1)[1].strip()
            try:
                info = json.loads(raw_json)
            except json.JSONDecodeError as exc:
                return f"ERROR decoding image metadata for {path}: {exc}", None
            if not info.get("ok"):
                return f"ERROR: {info.get('error', 'unknown image error')}", None
            b64 = info.get("b64", "")
            raw_bytes = int(info.get("bytes") or 0)
            if len(b64) * 3 // 4 > MAX_BASE64_BYTES:
                return (
                    f"ERROR: Image {path} is too large ({raw_bytes} bytes). "
                    "Retry with smaller max_dim or crop."
                ), None
            mime = info.get("mime", "image/png")
            desc = (
                f"Loaded image {path} (orig={info.get('orig_size')}, "
                f"sent={info.get('sent_size')}, crop={info.get('crop')}, bytes={raw_bytes})."
            )
            part = {
                "type": "image_url",
                "image_url": {"url": f"data:{mime};base64,{b64}"},
            }
            return desc, {"label": f"[Image: {path}] {desc}", "part": part}

        async def handle_exec_task(args: dict[str, Any]) -> tuple[str, list[dict[str, Any]], bool]:
            nonlocal has_written_output
            command = args.get("command")
            if not isinstance(command, str) or not command.strip():
                return "ERROR: 'command' must be a non-empty string.", [], False
            timeout_sec = int(args.get("timeout_sec", 120) or 120)
            timeout_sec = max(5, min(180, timeout_sec))
            code, stdout, stderr = await run_shell(command, timeout_sec=timeout_sec)
            if (
                code == 0
                and "/app/output" in command
                and any(tok in command for tok in (">", "write", "save", "dump", "cp ", "mv "))
            ):
                has_written_output = True
            text = smart_truncate(f"exit_code: {code}\nstdout:\n{stdout}\nstderr:\n{stderr}")
            return text, [], code != 0

        async def handle_read_image(args: dict[str, Any]) -> tuple[str, list[dict[str, Any]], bool]:
            path = args.get("path")
            if not isinstance(path, str) or not path.strip():
                return "ERROR: 'path' must be a non-empty string.", [], False
            max_dim = int(args.get("max_dim", 1280) or 1280)
            crop = args.get("crop")
            if crop is not None and (not isinstance(crop, list) or len(crop) != 4):
                return "ERROR: 'crop' must be [x1, y1, x2, y2].", [], False
            desc, img = await prepare_image(path, max_dim=max_dim, crop=crop)
            return desc, ([img] if img else []), img is None

        async def handle_render_pdf(args: dict[str, Any]) -> tuple[str, list[dict[str, Any]], bool]:
            nonlocal img_counter
            path = args.get("path")
            if not isinstance(path, str) or not path.strip():
                return "ERROR: 'path' must be a non-empty string.", [], False
            pages = parse_page_spec(str(args.get("pages", "1-2")), max_pages=4)
            dpi = max(90, min(220, int(args.get("dpi", 140) or 140)))
            max_dim = max(600, min(1600, int(args.get("max_dim", 1280) or 1280)))
            include_text = bool(args.get("include_text", True))
            parts_out: list[str] = []
            if include_text:
                info_cmd = (
                    f"(pdfinfo {shlex.quote(path)} 2>/dev/null | grep -E '^Pages:' || true); "
                    f"pdftotext -layout {shlex.quote(path)} - 2>&1"
                )
                _, t_out, t_err = await run_shell(info_cmd, timeout_sec=45)
                parts_out.append(
                    f"--- PDF TEXT ({path}) ---\n{smart_truncate(t_out + t_err, 6500)}"
                )
            images: list[dict[str, Any]] = []
            img_counter += 1
            batch_tag = img_counter
            for pno in pages:
                prefix = f"/tmp/agy_pdf_{batch_tag}_{pno}"
                rcmd = (
                    f"rm -f {shlex.quote(prefix)}*.png && "
                    f"pdftoppm -png -r {dpi} -f {pno} -l {pno} {shlex.quote(path)} {shlex.quote(prefix)} && "
                    f"ls -1 {shlex.quote(prefix)}*.png | head -n 1"
                )
                code, r_out, r_err = await run_shell(rcmd, timeout_sec=45)
                img_path = r_out.strip().splitlines()[-1].strip() if r_out.strip() else ""
                if code != 0 or not img_path:
                    parts_out.append(f"Page {pno} render ERROR: {r_err or r_out}"[:400])
                    continue
                desc, img = await prepare_image(img_path, max_dim=max_dim)
                parts_out.append(f"Page {pno}: {desc}")
                if img:
                    img["label"] = f"[PDF {path} page {pno}] {desc}"
                    images.append(img)
            return "\n".join(parts_out), images, not images and not include_text

        async def handle_gui_desktop_shot(
            args: dict[str, Any],
        ) -> tuple[str, list[dict[str, Any]], bool]:
            max_dim = int(args.get("max_dim", 1280) or 1280)
            crop = args.get("crop")
            if crop is not None and (not isinstance(crop, list) or len(crop) != 4):
                return "ERROR: 'crop' must be [x1, y1, x2, y2].", [], False
            out_path = "/tmp/agy_desktop_screen.png"
            cmd = f"python3 -c {shlex.quote(_GUI_DESKTOP_SHOT_SCRIPT)} {shlex.quote(out_path)}"
            code, stdout, stderr = await run_shell(cmd, timeout_sec=45)
            if code != 0:
                return f"ERROR desktop screenshot: {stderr or stdout}"[:800], [], True
            try:
                info = json.loads(stdout.strip().splitlines()[-1])
            except (json.JSONDecodeError, IndexError):
                return f"ERROR parsing screenshot response: {stdout[:500]}", [], True
            if not info.get("ok"):
                return f"ERROR desktop screenshot: {info}", [], True
            desc, img = await prepare_image(out_path, max_dim=max_dim, crop=crop)
            return desc, ([img] if img else []), img is None

        async def handle_gui_desktop_action(
            args: dict[str, Any],
        ) -> tuple[str, list[dict[str, Any]], bool]:
            actions: list[dict[str, Any]] = []
            if isinstance(args.get("action"), dict):
                actions.append(args["action"])
            if isinstance(args.get("actions"), list):
                actions.extend(a for a in args["actions"] if isinstance(a, dict))
            if not actions:
                return "ERROR: Provide 'action' (object) or 'actions' (array).", [], True
            payload = {
                "actions": actions[:12],
                "wait_after": float(args.get("wait_after", 0.6)),
            }
            cmd = (
                f"python3 -c {shlex.quote(_GUI_DESKTOP_ACTION_SCRIPT)} "
                f"{shlex.quote(json.dumps(payload, ensure_ascii=False))}"
            )
            code, stdout, stderr = await run_shell(cmd, timeout_sec=60)
            result_text = f"exit_code={code}\n{stdout}\n{stderr}".strip()
            had_error = code != 0 or '"ok": false' in stdout.lower()
            images: list[dict[str, Any]] = []
            if args.get("take_screenshot", True):
                s_desc, s_imgs, s_err = await handle_gui_desktop_shot({"max_dim": 1280})
                result_text += f"\n{s_desc}"
                images.extend(s_imgs)
                had_error = had_error or s_err
            return smart_truncate(result_text, 4000), images, had_error

        async def handle_gui_x11_shot(
            args: dict[str, Any],
        ) -> tuple[str, list[dict[str, Any]], bool]:
            display = str(args.get("display", ":99") or ":99")
            max_dim = int(args.get("max_dim", 1280) or 1280)
            crop = args.get("crop")
            if crop is not None and (not isinstance(crop, list) or len(crop) != 4):
                return "ERROR: 'crop' must be [x1, y1, x2, y2].", [], False
            out_path = "/tmp/agy_x11_screen.png"
            cmd = f"DISPLAY={shlex.quote(display)} import -window root {shlex.quote(out_path)} 2>&1"
            code, stdout, stderr = await run_shell(cmd, timeout_sec=30)
            if code != 0:
                return f"ERROR X11 screenshot ({display}): {stdout or stderr}"[:800], [], True
            desc, img = await prepare_image(out_path, max_dim=max_dim, crop=crop)
            return f"X11 {display}: {desc}", ([img] if img else []), img is None

        async def handle_gui_x11_action(
            args: dict[str, Any],
        ) -> tuple[str, list[dict[str, Any]], bool]:
            raw_actions = args.get("actions")
            if not isinstance(raw_actions, list) or not raw_actions:
                return "ERROR: 'actions' must be a non-empty array.", [], True
            display = str(args.get("display", ":99") or ":99")
            payload = {
                "display": display,
                "actions": [a for a in raw_actions if isinstance(a, dict)][:15],
                "wait_after": float(args.get("wait_after", 0.6)),
            }
            cmd = (
                f"python3 -c {shlex.quote(_GUI_X11_ACTION_SCRIPT)} "
                f"{shlex.quote(json.dumps(payload, ensure_ascii=False))}"
            )
            code, stdout, stderr = await run_shell(cmd, timeout_sec=60)
            result_text = f"exit_code={code}\n{stdout}\n{stderr}".strip()
            had_error = code != 0 or '"ok": false' in stdout.lower()
            images: list[dict[str, Any]] = []
            if args.get("take_screenshot", True):
                s_desc, s_imgs, s_err = await handle_gui_x11_shot(
                    {"display": display, "max_dim": 1280}
                )
                result_text += f"\n{s_desc}"
                images.extend(s_imgs)
                had_error = had_error or s_err
            return smart_truncate(result_text, 4000), images, had_error

        dispatch = {
            name: fn
            for name, fn in {
                "exec_task": handle_exec_task,
                "read_image": handle_read_image,
                "render_pdf_pages": handle_render_pdf,
                "gui_desktop_screenshot": handle_gui_desktop_shot,
                "gui_desktop_action": handle_gui_desktop_action,
                "gui_x11_screenshot": handle_gui_x11_shot,
                "gui_x11_action": handle_gui_x11_action,
            }.items()
            if name in active_tool_names
        }

        async def call_model(
            *, step: int, prefer_strong: bool, use_thinking: bool
        ) -> tuple[Any, str]:
            candidates = model_candidates(prefer_strong)
            max_images = MAX_IMAGES_IN_CONTEXT
            old_tool_limit = OLD_TOOL_OUTPUT_CHARS
            keep_recent = KEEP_RECENT_TOOL_MESSAGES
            reasoning_override: str | None = "medium" if (step == 0 or stuck_mode) else "low"
            disable_thinking = not use_thinking
            last_exc: Exception | None = None

            for attempt in range(18):
                rem = remaining_sec()
                if rem < 8.0:
                    if last_exc is not None:
                        raise last_exc
                    raise RuntimeError("Task wall-clock budget nearly exhausted.")

                now = time.monotonic()
                available = [k for k in candidates if cooldown_until.get(k, 0.0) <= now]
                if not available:
                    soonest_key = min(candidates, key=lambda k: cooldown_until.get(k, 0.0))
                    sleep_for = max(1.0, cooldown_until.get(soonest_key, now) - now)
                    if sleep_for > rem - 10.0:
                        if last_exc is not None:
                            raise last_exc
                        raise RuntimeError("All models rate-limited past task deadline.")
                    await asyncio.sleep(sleep_for)
                    available = [soonest_key]

                model_key = available[0]
                model_id = model_map[model_key]
                dropped = unsupported_params.setdefault(model_key, set())

                req_messages = build_model_messages(
                    messages,
                    max_images=max_images,
                    old_tool_limit=old_tool_limit,
                    keep_recent_tools=keep_recent,
                )
                while estimate_text_chars(req_messages) > MAX_CONTEXT_CHARS and (
                    max_images > 1 or old_tool_limit > 800
                ):
                    if old_tool_limit > 1200:
                        old_tool_limit = max(800, old_tool_limit // 2)
                        keep_recent = max(4, keep_recent - 2)
                    elif max_images > 1:
                        max_images = 1
                    else:
                        break
                    req_messages = build_model_messages(
                        messages,
                        max_images=max_images,
                        old_tool_limit=old_tool_limit,
                        keep_recent_tools=keep_recent,
                    )

                if max_images == 0 and last_saw_image:
                    req_messages.append(
                        {
                            "role": "user",
                            "content": "Ảnh chưa đọc được ở gateway. Hãy tạo lại ảnh PNG/JPEG hoặc render lại đúng trang PDF trước khi dùng dữ liệu từ ảnh.",
                        }
                    )
                options: dict[str, Any] = {
                    "model": model_id,
                    "messages": req_messages,
                    "tools": active_tools,
                    "tool_choice": "auto",
                    "stream": False,
                }
                if "parallel_tool_calls" not in dropped:
                    options["parallel_tool_calls"] = False

                if model_key == "v-pro":
                    if (
                        not disable_thinking
                        and reasoning_override
                        and "reasoning_effort" not in dropped
                    ):
                        options["reasoning_effort"] = reasoning_override
                        options["max_tokens"] = 8192
                    else:
                        options["max_tokens"] = 4096
                elif model_key in ("v-swift", "v-flash"):
                    if (
                        not disable_thinking
                        and "extra_body" not in dropped
                        and (stuck_mode or last_saw_image)
                    ):
                        options["extra_body"] = {"chat_template_kwargs": {"enable_thinking": True}}
                        options["max_tokens"] = 8192
                    else:
                        if "extra_body" not in dropped:
                            options["extra_body"] = {
                                "chat_template_kwargs": {"enable_thinking": False}
                            }
                        options["max_tokens"] = 4096
                else:
                    options["max_tokens"] = 4096

                await _RPM_LIMITER.acquire(max_wait_sec=max(1.0, min(35.0, rem - 15.0)))
                per_call_timeout = min(90.0, remaining_sec() - 2.0)
                if per_call_timeout <= 0:
                    raise TimeoutError("Task budget exhausted while waiting for a model slot.")
                try:
                    response = await client.chat.completions.create(
                        timeout=per_call_timeout, **options
                    )
                    rate_limit_hits[model_key] = 0
                    return response, model_key
                except RateLimitError as exc:
                    last_exc = exc
                    hits = rate_limit_hits.get(model_key, 0) + 1
                    rate_limit_hits[model_key] = hits
                    retry_after = extract_retry_after(exc)
                    backoff = retry_after if retry_after is not None else min(40.0, 12.0 * hits)
                    cooldown_until[model_key] = time.monotonic() + backoff
                    continue
                except (APIConnectionError, APITimeoutError) as exc:
                    last_exc = exc
                    cooldown_until[model_key] = time.monotonic() + 8.0
                    continue
                except InternalServerError as exc:
                    last_exc = exc
                    msg_text = str(exc)
                    if max_images and "failed to load image" in msg_text.lower():
                        # Advise the agent to render again. Avoid retrying identical invalid bytes.
                        max_images = 0
                        continue
                    if _is_param_error(msg_text):
                        for p in ("reasoning_effort", "extra_body", "parallel_tool_calls"):
                            if p in msg_text.lower() or p in options:
                                dropped.add(p)
                        disable_thinking = True
                        continue
                    cooldown_until[model_key] = time.monotonic() + 10.0
                    continue
                except BadRequestError as exc:
                    last_exc = exc
                    msg_text = str(exc)
                    if _is_context_error(msg_text):
                        if max_images > 1:
                            max_images = 1
                        elif old_tool_limit > 600:
                            old_tool_limit = max(400, old_tool_limit // 2)
                            keep_recent = max(2, keep_recent - 2)
                        elif max_images > 0:
                            max_images = 0
                        continue
                    if _is_param_error(msg_text):
                        for p in ("reasoning_effort", "extra_body", "parallel_tool_calls"):
                            if p in options:
                                dropped.add(p)
                        disable_thinking = True
                        continue
                    if "image" in msg_text.lower() and max_images > 0:
                        max_images = 0
                        continue
                    raise
                except APIStatusError as exc:
                    last_exc = exc
                    if exc.status_code == 429:
                        cooldown_until[model_key] = time.monotonic() + 25.0
                        continue
                    if exc.status_code >= 500:
                        cooldown_until[model_key] = time.monotonic() + 10.0
                        continue
                    raise

            if last_exc is not None:
                raise last_exc
            raise RuntimeError("Exhausted model call retries without a response.")

        pro_streak = 0
        try:
            for step in range(MAX_TURNS):
                rem = remaining_sec()
                if rem <= 12.0:
                    raise TimeoutError("Task deadline reached before final response.")
                if (rem <= FINAL_WARNING_SEC or step >= MAX_TURNS - 12) and not final_warning_sent:
                    final_warning_sent = True
                    reason = (
                        f"chỉ còn khoảng {int(rem)} giây"
                        if rem <= FINAL_WARNING_SEC
                        else f"đã đến lượt {step}/{MAX_TURNS}"
                    )
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                f"CẢNH BÁO GIỚI HẠN: {reason}. "
                                "Hãy hoàn tất ngay, kiểm tra file /app/output và lưu mọi thay đổi "
                                "trên phần mềm/GUI rồi kết thúc."
                            ),
                        }
                    )

                prefer_strong = (
                    step == 0
                    or stuck_mode
                    or (has_written_output and step >= 2)
                    or (last_saw_image and pro_streak < 2)
                )
                use_thinking = step == 0 or stuck_mode or last_saw_image

                response, used_key = await call_model(
                    step=step, prefer_strong=prefer_strong, use_thinking=use_thinking
                )
                pro_streak = pro_streak + 1 if used_key == "v-pro" else 0
                choice = response.choices[0]
                message = choice.message
                usage_dump = (
                    response.usage.model_dump() if getattr(response, "usage", None) else None
                )
                trajectory.append(
                    {
                        "step": step,
                        "elapsed_sec": round(time.monotonic() - start_ts, 2),
                        "response_id": response.id,
                        "model": response.model,
                        "finish_reason": choice.finish_reason,
                        "usage": usage_dump,
                        "content": redact_secrets(message.content or "", secrets),
                        "tool_calls": [call.model_dump() for call in (message.tool_calls or [])],
                    }
                )
                trajectory_path.write_text(
                    json.dumps(trajectory, ensure_ascii=False, indent=2), encoding="utf-8"
                )

                assistant_msg = message.model_dump(exclude_none=True)
                # Strip reasoning_content if huge to preserve context across turns
                if isinstance(assistant_msg.get("reasoning_content"), str):
                    assistant_msg.pop("reasoning_content", None)
                messages.append(assistant_msg)

                if not message.tool_calls and choice.finish_reason == "length":
                    length_continuations += 1
                    if length_continuations > 3:
                        raise RuntimeError(
                            "Model exceeded the response length limit three times in a row."
                        )
                    stuck_mode = False
                    cooldown_until[used_key] = time.monotonic() + 2.0
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                "Phản hồi trước bị cắt do vượt giới hạn token. Hãy tiếp tục ngắn gọn "
                                "và gọi tool ngay để hoàn thành nhiệm vụ."
                            ),
                        }
                    )
                    continue

                if not message.tool_calls:
                    if output_files:
                        check = shlex.join(["python3", "-c", _CHECK_OUTPUT_SCRIPT, *output_files])
                        code, stdout, stderr = await run_shell(check, timeout_sec=10)
                        if code != 0:
                            output_checks_failed += 1
                            issue = smart_truncate(stdout or stderr or "Output check failed.", 1500)
                            if output_checks_failed > 2:
                                raise RuntimeError(f"Invalid required output: {issue}")
                            messages.append(
                                {
                                    "role": "user",
                                    "content": f"Kiểm tra đầu ra phát hiện lỗi. Hãy sửa file rồi kết thúc.\n{issue}",
                                }
                            )
                            continue
                    break

                length_continuations = 0
                pending_images: list[dict[str, Any]] = []
                turn_had_error = False
                last_saw_image = False

                for call in message.tool_calls:
                    tool_name = call.function.name
                    error: str | None = None
                    args: dict[str, Any] = {}
                    if tool_name not in dispatch:
                        error = f"Unsupported tool: {tool_name}. Available: {', '.join(dispatch)}."
                    else:
                        try:
                            parsed = json.loads(call.function.arguments or "{}")
                        except json.JSONDecodeError:
                            parsed = None
                        if not isinstance(parsed, dict):
                            error = f"Tool '{tool_name}' arguments must be a valid JSON object."
                        else:
                            args = parsed

                    invalid_tool_calls = invalid_tool_calls + 1 if error else 0
                    if invalid_tool_calls >= 3:
                        raise RuntimeError(
                            "Model repeated invalid tool calls three times; stopping this trial."
                        )

                    if error:
                        output_text = error
                        turn_had_error = True
                    else:
                        sig = f"{tool_name}:{json.dumps(args, sort_keys=True, ensure_ascii=False)[:220]}"
                        recent_call_sigs.append(sig)
                        if len(recent_call_sigs) > 8:
                            recent_call_sigs.pop(0)
                        output_text, imgs, had_err = await dispatch[tool_name](args)
                        if imgs:
                            pending_images.extend(imgs)
                            last_saw_image = True
                        if had_err:
                            turn_had_error = True

                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call.id,
                            "content": smart_truncate(redact_secrets(output_text, secrets)),
                        }
                    )

                if pending_images:
                    img_parts: list[dict[str, Any]] = []
                    for item in pending_images[-MAX_IMAGES_IN_CONTEXT:]:
                        img_parts.append({"type": "text", "text": item["label"]})
                        img_parts.append(item["part"])
                    messages.append({"role": "user", "content": img_parts})

                recent_errors = recent_errors + 1 if turn_had_error else 0
                counts = Counter(recent_call_sigs[-6:])
                repeated = any(v >= 3 for v in counts.values())
                stuck_mode = repeated or recent_errors >= 2
                if repeated:
                    recent_call_sigs.clear()
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                "Bạn đang lặp lại cùng một thao tác nhiều lần. "
                                "Hãy kiểm tra lại trạng thái thực tế và đổi cách tiếp cận."
                            ),
                        }
                    )
            else:
                raise RuntimeError(f"Harness reached {MAX_TURNS} model turns without finishing")
        finally:
            await client.close()
