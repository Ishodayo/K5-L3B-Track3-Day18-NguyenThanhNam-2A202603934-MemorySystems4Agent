# Báo cáo cá nhân — Day18 Track3: Memory Systems for AI Agent

## Thông tin và cách tái hiện

- Họ và tên: Nguyễn Thành Nam
- MSSV: 2A202603934
- Link repo và commit code đã chạy: https://github.com/Ishodayo/K5-L3B-Track3-Day18-NguyenThanhNam-2A202603934-MemorySystems4Agent — commit code: `ec0328d`
- Môi trường: Windows, Python 3.15.2, PowerShell, chạy hoàn toàn offline (không API key).
- Cài đặt và chạy (từ root repo):

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r lab/config/requirements.txt
.venv\Scripts\python.exe lab/tools/check_frozen.py
.venv\Scripts\python.exe lab/tools/test_lab.py lab/tests/autograder -q
.venv\Scripts\python.exe lab/tools/test_lab.py lab/tests/student -q
.venv\Scripts\python.exe lab/src/benchmark.py
```

Log thật nằm ở `lab/results/pytest-core.txt`, `lab/results/pytest-student.txt`, `lab/results/benchmark.txt`.

## Thiết kế CP1–CP3

**Ba lớp memory** (tách vai trò, không lớp nào thay lớp nào):

| Lớp | Nơi lưu | Phạm vi | Code |
|---|---|---|---|
| Short-term (recent messages) | RAM, theo thread | 1 thread | `CompactMemoryManager.state[...]["messages"]` |
| Compact summary | RAM, theo thread | 1 thread, phần lịch sử cũ | `CompactMemoryManager._compact`, `render_summary` |
| Persistent profile | `state/profiles/<user>/User.md` | mọi thread, mọi instance của cùng user | `UserProfileStore`, `upsert_facts` |

**Estimator** (`estimate_tokens`): `ceil(len(text.strip()) / 4)`; chuỗi rỗng/khoảng trắng = 0. Một hàm duy nhất dùng cho cả Baseline, Advanced, compact và benchmark nên hai agent được đo cùng thước.

**Hồ sơ `User.md`**: markdown, mỗi fact một dòng `- field: value`, field theo `PROFILE_FIELDS` (name, location, profession, response_style, interests, favorite_drink, favorite_food, pet). Field đơn (tên, nơi ở, nghề...) thì giá trị mới **ghi đè** giá trị cũ — đây là cơ chế correction. `response_style` và `interests` là field nhiều giá trị, giữ 3 ghi chú mới nhất để không mất preference cũ nhưng file không phình vô hạn.

**Bảo vệ đường dẫn / tách user** (`UserProfileStore.path_for`): ID chỉ gồm `[a-z0-9_-]` dùng trực tiếp làm tên thư mục; ID có ký tự khác (`../`, `\`, `:`, dấu tiếng Việt) hoặc có chữ hoa được thay ký tự lạ bằng `_` và gắn 10 ký tự SHA-1 của ID gốc. Sau đó kiểm tra `path.resolve().is_relative_to(root)`, nếu không thì `ValueError`. Vì vậy `../../outside` không thoát được thư mục profile, và hai ID khác nhau không bao giờ chung file (kể cả `Nam`/`nam` trên Windows vốn không phân biệt hoa thường).

**Trích fact** (`extract_profile_updates`): tách câu bằng `split_sentences`, rồi:
- Bỏ câu hỏi (có `?`, "là gì", "ở đâu", "như thế nào"...) và câu yêu cầu ("nhắc lại", "tóm tắt", câu điều kiện "Nếu ...").
- Nơi ở (`_extract_location`): chỉ nhận địa danh (từ `find_known_locations`) đứng ngay sau "ở/tại/sang" hoặc "nơi ở ... là"; bỏ nếu trong cùng mệnh đề có phủ định ("không còn", "không sống", "chứ không", "lúc đầu", "trước đó"), hoặc ngay sau là "chỉ là ..."/"đi họp"/"công tác". Nhiều địa danh hợp lệ trong một câu → lấy cái sau cùng. Ví dụ "giờ mình đang ở Huế chứ không còn ở Đà Nẵng" → Huế; "Hà Nội chỉ là nơi đi họp" → bỏ.
- Nghề (`_extract_profession`): cụm `<từ> engineer/manager/developer/scientist/...`; bỏ nếu bị phủ định hoặc theo sau là "chỉ là"; nếu câu có chữ "đùa" thì chỉ nhận nghề đứng sau "nghề ... vẫn là". Ví dụ "Product manager chỉ là câu đùa, nghề của mình vẫn là backend engineer" → backend engineer.
- Tên, đồ uống, món ăn, thú cưng, style, sở thích: mẫu câu chung ("tên là X", "đồ uống yêu thích là X", "nuôi X", "muốn/hãy ... trả lời ngắn gọn/bullet...", "mình thích/quan tâm đến X").

**Compact** (`CompactMemoryManager.append`): sau mỗi lần append, nếu `tokens(summary) + tokens(messages) > threshold_tokens` **và** còn tin cũ ngoài `keep_messages` thì nén phần cũ. Summary gồm `Facts:` (fact trích từ tin user cũ, gộp với fact của các lần nén trước, fact mới thắng) và `Earlier:` (snippet ≤ 80 ký tự của 6 tin gần nhất bị nén). Nhờ gộp fact, lần nén thứ N không làm mất fact của lần nén 1; nhờ giới hạn snippet, summary không lớn dần. Counter chỉ tăng khi thực sự có tin bị nén; mỗi thread có state riêng. Ngưỡng là điều kiện kích hoạt, không phải trần cứng.

**Baseline** (`agent_baseline.py`): lưu message theo `thread_id`; fact chỉ trích từ tin trong thread hiện tại → nhớ trong thread, quên ở thread mới; không tạo `User.md`. Prompt của lượt = toàn bộ lịch sử thread (gồm tin hiện tại đúng 1 lần).

**Advanced** (`agent_advanced._reply_offline`) theo đúng thứ tự: trích fact → `upsert_facts` vào `User.md` → append user vào compact memory → đo prompt = `User.md` + summary + recent (tin hiện tại đã nằm trong recent, không cộng lần hai) → sinh trả lời từ hồ sơ đọc từ đĩa → append assistant → cộng counter. Compact memory dùng khoá `user::thread` để hai user trùng tên thread không lẫn lịch sử.

**Sinh câu trả lời offline** (`answer_from_facts`, dùng chung cho cả hai agent để khác biệt chỉ nằm ở memory): xác định field được hỏi bằng từ khoá ("tên", "ở đâu", "nghề", "style", "đồ uống"...) và trả lời từng field; field chưa biết thì nói "mình chưa có thông tin này" thay vì đoán. Hồ sơ chỉ giữ giá trị mới nhất nên câu trả lời không liệt kê cả giá trị cũ lẫn mới.

## Hai bảng benchmark CP4

Nguồn: `lab/results/benchmark.txt` (offline, compact threshold = 600 token, keep = 4 message).

**Standard** — 10 conversation / 101 lượt / 14 câu recall

| Agent | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|---|---:|---:|---:|---:|---:|---:|
| Baseline | 2756 | 11746 | 0 | 1 | 0 | 0 |
| Advanced | 2839 | 24180 | 1 | 5 | 608 | 0 |

**Long-Context Stress** — 1 conversation / 16 lượt / 3 câu recall

| Agent | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|---|---:|---:|---:|---:|---:|---:|
| Baseline | 2798 | 22333 | 0 | 1 | 0 | 0 |
| Advanced | 3014 | 9263 | 1 | 4.67 | 597 | 13 |

**Cách đo:**
- *Recall*: chuẩn hoá NFC + `casefold()` cho cả câu trả lời và chuỗi kỳ vọng; đủ mọi chuỗi = 1, một phần = 0.5, không có hoặc expected rỗng = 0; lấy trung bình trên mọi câu recall.
- *Quality 0–5* (heuristic, không phải đánh giá ngữ nghĩa của LLM): `3 × recall_points + 1 (nếu trả lời gọn, 1–80 từ) + 1 (nếu không có câu "chưa có thông tin / không biết")`; câu rỗng = 0.
- *Agent tokens only*: tổng `estimate_tokens(user) + estimate_tokens(assistant)` mọi lượt, gồm cả lượt recall.
- *Prompt tokens processed*: tổng context thực sự dùng ở mọi lượt (Baseline: toàn bộ lịch sử; Advanced: User.md + summary + recent).
- *Memory growth*: tổng `file_size(User.md)` sau − trước của mọi user trong suite. *Compactions*: tổng trên mọi training và recall thread.
- *Giao thức*: mỗi conversation nạp vào training thread riêng; ngay sau đó mỗi câu recall dùng một thread mới; hồ sơ giữ qua các conversation trong cùng suite. Mỗi suite chạy trong `tempfile.TemporaryDirectory` riêng (`dataclasses.replace(config, state_dir=...)`), nên không dùng lại hồ sơ cũ và không đụng thư mục `state/` thật. Agent không bao giờ nhận `expected_contains`.
- *Lặp lại*: chạy `benchmark.py` hai lần trên Windows, output giống hệt từng byte (cùng SHA-256).

## Phân tích và test CP5

**Recall qua instance mới.** Advanced trả lời từ `User.md` đọc lại từ đĩa, nên tạo instance mới và hỏi ở thread mới vẫn có fact; Baseline chỉ có lịch sử thread nên recall = 0 ở thread mới (quality = 1 vì câu trả lời gọn nhưng toàn "chưa có thông tin").

**Vì sao Advanced tốn prompt hơn ở hội thoại ngắn.** Ở Standard, mỗi conversation chỉ ~10 lượt ngắn, tổng context chưa vượt 600 token nên không có lần compact nào; trong khi đó lượt nào Advanced cũng mang thêm `User.md` (~600 byte) vào prompt. Kết quả prompt 24180 so với 11746 (~2.1 lần). Đây là chi phí cố định của persistent memory.

**Compact ở thread dài.** Ở Stress, mỗi lượt ~150–250 token; Baseline gửi lại toàn bộ lịch sử nên prompt tăng gần bậc hai theo số lượt (22333). Advanced nén 13 lần, mỗi lượt chỉ mang hồ sơ + summary ngắn + 4 tin gần nhất → 9263 (~41% Baseline) mà vẫn recall đủ tên, nghề, nơi ở mới (Đà Nẵng) và style "3 bullet". *Trade-off*: hội thoại ngắn thì Advanced đắt hơn; hội thoại dài thì rẻ hơn rõ rệt. Agent tokens only gần như bằng nhau (khác nhau chỉ do độ dài câu trả lời), cho thấy chênh lệch nằm ở context lặp lại chứ không ở nội dung hội thoại.

**Memory growth.** User.md tăng ~600 byte mỗi suite. Field đơn bị ghi đè nên không tăng theo số lần đính chính; field nhiều giá trị giới hạn 3 ghi chú. Đây vẫn là chi phí thật: mỗi lượt Advanced phải đọc lại toàn bộ file.

**Giới hạn và rủi ro:**
- Luật trích fact viết tay và được thiết kế sau khi đọc dạng câu của dataset, nên recall 1.0 trên dataset **không** chứng minh agent hiểu mọi cách nói. Nơi ở chỉ nhận địa danh có trong `KNOWN_LOCATIONS`; nghề chỉ nhận cụm kết thúc bằng engineer/manager/developer/...; đã thử và xác nhận các câu "Mình chuyển nhà ra Hà Nội rồi" (không có "ở/tại" trước địa danh), "Mình đang sinh sống tại Gia Lai" (Gia Lai không có trong danh sách) và "Mình là kế toán" (nghề không có đuôi engineer/manager...) đều bị bỏ sót.
- Fact sai có thể bị ghi nếu câu khẳng định mơ hồ (ví dụ nói "mình ở X" khi ý là đang ở tạm); không có confidence threshold.
- Summary chỉ giữ fact theo `PROFILE_FIELDS` và snippet 80 ký tự, nên chi tiết khác trong phần bị nén (ví dụ các con số tin tức ở bộ stress) bị mất. Test prompt-load chứng minh có giảm context, không chứng minh summary giữ đủ nội dung.
- Recall so khớp chuỗi: câu trả lời có chuỗi đúng vẫn có thể sai ý; vì vậy test cá nhân kiểm tra thêm giá trị cũ **không** xuất hiện. Quality 4.67 ở Stress là do một câu trả lời > 80 từ (style lưu 3 ghi chú dài), không phải trả lời sai — giới hạn của heuristic.

**Bốn test cá nhân** (`lab/tests/student/test_agents.py`, log `lab/results/pytest-student.txt`, đều dùng `tmp_path`, offline, ngưỡng compact 120 token / keep 2):
1. `test_user_markdown_read_write_edit`: tạo User.md qua agent, correction Cần Thơ → Vũng Tàu phải xoá giá trị cũ khỏi file, `edit_text` chỉ thay lần đầu và trả False khi không thấy, `Nam` ≠ `nam`.
2. `test_compact_trigger`: thread dài nén ≥ 2 lần, giữ đúng 2 message cuối, summary vẫn chứa tên + nghề của tin đầu tiên, summary nhỏ hơn phần lịch sử bị thay, thread khác có counter 0.
3. `test_cross_session_recall` (**ca ngoài dataset**: tên Hoàng Minh, user ID `minh`, xưng "em", Hải Phòng → Quy Nhơn, nhiễu Đà Lạt "nơi đi họp" và "frontend developer chỉ là câu đùa"): instance mới + thread mới trả lời đúng và không chứa giá trị cũ/nhiễu; Baseline nhớ trong thread cũ, quên ở thread mới, không tạo file; user khác không thấy hồ sơ.
4. `test_compact_reduces_prompt_load_on_long_thread`: 31 lượt dài, prompt Advanced < 1/2 Baseline, agent tokens gần bằng nhau, và Advanced vẫn nhớ fact ở lượt đầu sau nhiều lần nén.

Log core: `lab/results/pytest-core.txt` (27 test autograder pass). Toàn bộ `lab/tools/test_lab.py -q` (smoke + frozen + autograder + student) đều pass.

**Lỗi đã tìm và sửa:**
- *Trùng file khi user ID chỉ khác hoa/thường*: ban đầu `path_for("Nam")` và `path_for("nam")` cho hai đường dẫn khác nhau trên Linux nhưng trùng file trên Windows. Sửa: ID có chữ hoa được gắn hash. Kiểm lại bằng assertion cuối của test 1.
- *Câu recall không bắt đầu bằng "Nhắc lại"*: câu "Sang thread mới rồi, nhắc lại giúp mình tên, ..." không có dấu `?` nên bị coi là câu kể, agent chỉ trả "Đã ghi nhận." (recall stress câu 1 = 0). Sửa: coi câu chứa "nhắc lại"/"tóm tắt" ở bất kỳ vị trí nào là yêu cầu. Kiểm lại: stress recall lên 1.0, autograder vẫn pass.

## Bonus và tự đánh giá

Không thực hiện bonus (B1–B3 = 0/10). Live mode chưa bật; code chỉ chạy offline.

Tự đánh giá phần bắt buộc (dựa trên test và bằng chứng ở trên; điểm cuối do TA quyết định sau khi đọc code và vấn đáp):

| Mã | Tự chấm | Ghi chú |
|---|---:|---|
| C1 | 5/5 | estimator dùng chung, test cp1 pass |
| C2 | 10/10 | CRUD, containment, tách user |
| C3 | 15/15 | recent giữ đúng, summary kế thừa fact, giảm prompt ở luồng dài |
| C4 | 10/10 | nhớ cùng thread, quên thread mới, counter đủ lượt |
| C5 | 15/15 | đọc lại sau instance mới, prompt gồm profile + summary + recent |
| C6 | 8/10 | correction/nhiễu đúng trên dataset và ca ngoài dataset, nhưng luật trích fact còn hẹp |
| C7 | 10/10 | đủ 6 cột, công thức quality ghi rõ |
| C8 | 10/10 | recall thread mới, state sạch, không đọc expected |
| C9 | 5/5 | 4 test có assertion trên kết quả quan sát được |
| C10 | 9/10 | đủ mục; số liệu chỉ từ mô phỏng offline |
| **Tổng** | **97/100** | Bonus 0/10 |

## AI, tài liệu tham khảo và khó khăn

- **Công cụ AI:** Claude (Anthropic) qua Claude Code được dùng để đọc đề, đề xuất thiết kế, hỗ trợ viết code trong `lab/src/` và `lab/tests/student/`, và soạn bản nháp báo cáo này. Người nộp đã đọc lại code, chạy lại toàn bộ test và benchmark trên máy Windows của mình (log trong `lab/results/`), và đối chiếu từng mục với RUBRIC/CONTRACTS.
- **Cách kiểm chứng:** autograder 27/27, test cá nhân 4/4 (gồm ca ngoài dataset), `check_frozen.py` OK 39/39, benchmark chạy hai lần cho output giống hệt; đọc trực tiếp `User.md` sinh ra để đối chiếu với câu trả lời, không chỉ nhìn chuỗi kỳ vọng.
- **Tài liệu:** `docs/contracts.md`, `docs/CHECKPOINTS.md`, `docs/student_guide.md`, helper `lab/src/vi_text.py`.
- **Khó khăn:** phân biệt nơi ở thật với địa danh nhắc tới (đi họp, nơi cũ, "có nhắc Huế"); giữ summary ngắn mà không mất fact qua nhiều lần nén; giải thích được vì sao Advanced tốn prompt hơn ở hội thoại ngắn nhưng rẻ hơn ở hội thoại dài.
