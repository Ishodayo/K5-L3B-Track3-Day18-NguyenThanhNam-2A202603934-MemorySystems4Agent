from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from vi_text import find_known_locations, normalize_text, split_sentences

# Schema gợi ý (CHO SẴN): các field mà câu hỏi recall trong `lab/raw-data/` cần tới.
# Không bắt buộc lưu đúng dạng key-value này (lưu câu khẳng định nguyên văn rồi truy xuất
# theo từ khoá cũng được); tách fact thành field có cấu trúc là hướng bonus "Entity extraction".
PROFILE_FIELDS = {
    "name": "Tên",
    "location": "Nơi ở hiện tại",
    "profession": "Nghề nghiệp hiện tại",
    "response_style": "Style trả lời mong muốn",
    "interests": "Mối quan tâm kỹ thuật",
    "favorite_drink": "Đồ uống yêu thích",
    "favorite_food": "Món ăn yêu thích",
    "pet": "Thú cưng",
}


def estimate_tokens(text: str) -> int:
    """Ước lượng token xác định: khoảng 4 ký tự (sau khi bỏ khoảng trắng hai đầu) ~ 1 token.

    - Chuỗi rỗng / chỉ có khoảng trắng -> 0.
    - Chuỗi có nội dung -> số nguyên dương (làm tròn lên).
    Dùng chung cho cả Baseline, Advanced và benchmark để so sánh công bằng.
    """

    stripped = (text or "").strip()
    if not stripped:
        return 0
    return (len(stripped) + 3) // 4


# Các field lưu nhiều giá trị (giữ tối đa N ghi chú gần nhất), còn lại là field đơn: giá trị mới thay giá trị cũ.
MULTI_VALUE_FIELDS = {"response_style": 3, "interests": 3}
_FACT_LINE = re.compile(r"^- (\w+): (.*)$")
_SAFE_ID = re.compile(r"[^A-Za-z0-9_-]")


@dataclass
class UserProfileStore:
    """Lưu `User.md` bền vững: mỗi user một file `<root_dir>/<user_slug>/User.md`."""

    root_dir: Path

    def path_for(self, user_id: str) -> Path:
        user_id = str(user_id or "").strip()
        if not user_id:
            raise ValueError("user_id must not be empty")
        slug = _SAFE_ID.sub("_", user_id)
        if slug != user_id or slug != slug.lower():
            # ID có ký tự lạ (../, \\, :, dấu tiếng Việt...) hoặc chữ hoa -> thêm hash để hai ID khác nhau
            # không trùng file (kể cả trên Windows, nơi "Nam" và "nam" là cùng một thư mục).
            slug = f"{slug}-{hashlib.sha1(user_id.encode('utf-8')).hexdigest()[:10]}"
        root = Path(self.root_dir).resolve()
        path = (root / slug / "User.md").resolve()
        if not path.is_relative_to(root):
            raise ValueError(f"unsafe user_id: {user_id!r}")
        return path

    def read_text(self, user_id: str) -> str:
        path = self.path_for(user_id)
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8")

    def write_text(self, user_id: str, content: str) -> Path:
        path = self.path_for(user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        # newline="" để không đổi \n thành \r\n trên Windows -> file_size khớp số byte UTF-8.
        with path.open("w", encoding="utf-8", newline="") as handle:
            handle.write(content)
        return path

    def edit_text(self, user_id: str, search_text: str, replacement: str) -> bool:
        current = self.read_text(user_id)
        if not search_text or search_text not in current:
            return False
        self.write_text(user_id, current.replace(search_text, replacement, 1))
        return True

    def file_size(self, user_id: str) -> int:
        path = self.path_for(user_id)
        return path.stat().st_size if path.exists() else 0

    # ---- helper có cấu trúc (dùng ở CP3) ----
    def read_facts(self, user_id: str) -> dict[str, str]:
        """Đọc các dòng `- field: value` trong User.md thành dict."""

        facts: dict[str, str] = {}
        for line in self.read_text(user_id).splitlines():
            match = _FACT_LINE.match(line.strip())
            if match:
                facts[match.group(1)] = match.group(2).strip()
        return facts

    def upsert_facts(self, user_id: str, updates: dict[str, str]) -> bool:
        """Gộp fact mới vào hồ sơ. Field đơn: ghi đè (correction). Field nhiều giá trị: thêm, giữ N mới nhất.

        Trả về True nếu file thay đổi.
        """

        if not updates:
            return False
        facts = self.read_facts(user_id)
        for key, value in updates.items():
            value = normalize_text(value)
            if not value:
                continue
            limit = MULTI_VALUE_FIELDS.get(key)
            if limit:
                items = [x for x in facts.get(key, "").split(" | ") if x]
                items = [x for x in items if x.casefold() != value.casefold()] + [value]
                facts[key] = " | ".join(items[-limit:])
            else:
                facts[key] = value
        content = render_profile(facts)
        if content == self.read_text(user_id):
            return False
        self.write_text(user_id, content)
        return True


def render_profile(facts: dict[str, str]) -> str:
    """Hiển thị hồ sơ dạng markdown, theo thứ tự PROFILE_FIELDS cho dễ đọc."""

    ordered = [k for k in PROFILE_FIELDS if k in facts] + sorted(k for k in facts if k not in PROFILE_FIELDS)
    lines = ["# User Profile", ""]
    lines += [f"- {key}: {facts[key]}" for key in ordered]
    return "\n".join(lines) + "\n"


# ---------------- Trích fact từ câu nói ----------------

_QUESTION = re.compile(r"(là gì|\bgì\b|ở đâu|đâu mới|như thế nào|thế nào|bao nhiêu|có biết|phải không|không\s*$)", re.IGNORECASE)
_REQUEST_START = ("nhắc lại", "tóm tắt", "nếu ")
_NEGATION_BEFORE = re.compile(r"(không còn|không phải|không sống|chứ không|không ở|đừng|bỏ|trước đó|lúc đầu|nhắc|cũ)\s*(\S+\s*){0,3}$", re.IGNORECASE)
_NOISE_AFTER = re.compile(r"^\W*(chỉ là|chỉ để|không phải nơi)", re.IGNORECASE)
_JOB = re.compile(r"\b([A-Za-z][A-Za-z0-9+#.-]*\s+(?:engineer|manager|developer|scientist|analyst|designer|researcher|architect))\b", re.IGNORECASE)


def _is_question(sentence: str) -> bool:
    lowered = sentence.casefold()
    if sentence.rstrip().endswith("?"):
        return True
    if lowered.startswith(_REQUEST_START) or "nhắc lại" in lowered or "tóm tắt" in lowered:
        return True
    return bool(_QUESTION.search(lowered.rstrip(".! ")))


def _clean_value(text: str) -> str:
    return normalize_text(re.split(r"[.;!?]|,\s|\s(?:và|nhưng|vì|để)\s", text, maxsplit=1)[0]).strip(" ,:-")


def _extract_location(sentence: str) -> str | None:
    """Lấy nơi ở: địa danh đứng ngay sau 'ở/tại/sang' hoặc 'nơi ở ... là', không bị phủ định, không phải nhiễu."""

    chosen = None
    lowered = sentence.casefold()
    for name, pos in find_known_locations(sentence):
        before = lowered[:pos]
        after = lowered[pos + len(name):]
        positive_cue = re.search(r"(\bở|\btại|\bsang)\s+$", before) or re.search(r"nơi ở[^.]{0,20}\blà\s+$", before)
        if not positive_cue:
            continue
        clause_before = re.split(r"[,;]", before)[-1]
        if re.search(r"(không còn|không sống|không ở|chứ không|không phải|lúc đầu|trước đó)", clause_before):
            continue
        if _NOISE_AFTER.search(after) or re.match(r"^[^,.;]{0,40}(đi họp|bay ra họp|công tác)", after):
            continue
        chosen = name
    return chosen


def _extract_profession(sentence: str) -> str | None:
    lowered = sentence.casefold()
    joking = "đùa" in lowered
    chosen = None
    for match in _JOB.finditer(sentence):
        before = lowered[: match.start()]
        after = lowered[match.end():]
        clause_before = re.split(r"[,;]", before)[-1]
        if re.search(r"(không còn|không phải|chứ không|đừng|không làm)", clause_before):
            continue
        if _NOISE_AFTER.search(after):
            continue
        if joking and not re.search(r"(nghề[^,.;]*\b(?:vẫn )?là|vẫn là)\s+$", before):
            continue
        chosen = normalize_text(match.group(1))
    return chosen


def extract_profile_updates(message: str) -> dict[str, str]:
    """Chuyển câu nói thành fact ổn định (dict field -> value).

    Quy tắc chính:
    - Bỏ câu hỏi, câu yêu cầu nhắc lại và câu điều kiện ("Nếu ...").
    - Correction: lấy giá trị KHÔNG bị phủ định ("không còn ở X, giờ ở Y" -> Y).
    - Nhiễu: địa danh "chỉ là nơi đi họp", nghề "chỉ là câu đùa" bị bỏ qua.
    - Nhiều câu cùng nói một field -> câu sau thắng.
    """

    facts: dict[str, str] = {}
    for sentence in split_sentences(message):
        if _is_question(sentence):
            continue
        lowered = sentence.casefold()

        name = re.search(r"\btên (?:mình |tôi |em )?là\s+(.+)", sentence, re.IGNORECASE)
        if name:
            value = _clean_value(name.group(1))
            if value and len(value.split()) <= 4:
                facts["name"] = value

        location = _extract_location(sentence)
        if location:
            facts["location"] = location

        profession = _extract_profession(sentence)
        if profession:
            facts["profession"] = profession

        drink = re.search(r"đồ uống yêu thích(?: của mình| của tôi)?(?: vẫn)? là\s+(.+)", sentence, re.IGNORECASE)
        if drink:
            facts["favorite_drink"] = _clean_value(drink.group(1))

        food = re.search(r"món ăn yêu thích(?: của mình| của tôi)?(?: vẫn)? là\s+(.+)", sentence, re.IGNORECASE)
        if food:
            facts["favorite_food"] = _clean_value(food.group(1))

        pet = re.search(r"\bnuôi (?:một |1 |hai |2 )?(?:bé |con |chú |em )?(.+)", sentence, re.IGNORECASE)
        if pet:
            facts["pet"] = _clean_value(pet.group(1))

        about_answer = any(k in lowered for k in ("trả lời", "giải thích", "style"))
        style_words = any(k in lowered for k in ("ngắn", "gọn", "bullet", "ví dụ", "lan man", "cấu trúc"))
        wants = any(k in lowered for k in ("muốn", "thích", "hãy", "giữ"))
        if about_answer and style_words and wants:
            facts["response_style"] = normalize_text(sentence).rstrip(".")

        interest = re.search(r"\b(?:mình|tôi|em)(?: vẫn| còn| rất| đang| cũng)* (?:thích|quan tâm(?: nhiều)?(?: đến| tới)?) (.+)", sentence, re.IGNORECASE)
        if interest and "không thích" not in lowered and not about_answer:
            value = normalize_text(interest.group(1)).rstrip(".")
            # Chỉ nhận danh sách sở thích ngắn; bỏ mệnh đề bình luận dài ("thích tin này vì...", "quan tâm không phải...").
            vague = value.casefold().startswith(("tin ", "kiểu", "không", "điều", "cách", "các câu"))
            if not vague and len(value.split()) <= 15:
                facts["interests"] = value
    return facts


def summarize_messages(messages: list[dict[str, str]], max_items: int = 6) -> str:
    """Tóm tắt heuristic phần lịch sử cũ.

    - Gom fact ổn định trích từ tin nhắn user (câu sau thắng câu trước).
    - Giữ snippet ngắn (<= 80 ký tự) của tối đa `max_items` tin nhắn cuối để còn mạch hội thoại.
    """

    facts: dict[str, str] = {}
    for message in messages:
        if message.get("role") == "user":
            facts.update(extract_profile_updates(message.get("content", "")))
    notes = [_snippet(m) for m in messages[-max_items:]]
    return render_summary(facts, notes)


def _snippet(message: dict[str, str], limit: int = 80) -> str:
    text = normalize_text(message.get("content", ""))
    if len(text) > limit:
        text = text[:limit].rstrip() + "…"
    return f"{message.get('role', 'user')}: {text}"


def render_summary(facts: dict[str, str], notes: list[str]) -> str:
    parts = []
    if facts:
        parts.append("Facts: " + "; ".join(f"{k}={v}" for k, v in facts.items()))
    if notes:
        parts.append("Earlier: " + " | ".join(notes))
    return "\n".join(parts)


@dataclass
class CompactMemoryManager:
    """Compact memory cho thread dài: giữ nguyên `keep_messages` tin cuối, phần cũ nén vào summary.

    Kích hoạt khi tokens(summary) + tokens(messages) > threshold_tokens VÀ còn tin cũ để nén.
    Summary mới = fact cũ + fact mới (fact mới thắng) và snippet gần nhất, nên không làm mất fact cũ
    qua nhiều lần compact.
    """

    threshold_tokens: int
    keep_messages: int
    state: dict[str, dict[str, object]] = field(default_factory=dict)
    max_notes: int = 6

    def _thread(self, thread_id: str) -> dict[str, object]:
        if thread_id not in self.state:
            self.state[thread_id] = {"messages": [], "summary": "", "compactions": 0, "facts": {}, "notes": []}
        return self.state[thread_id]

    def context_tokens(self, thread_id: str) -> int:
        thread = self.state.get(thread_id)
        if not thread:
            return 0
        total = estimate_tokens(str(thread["summary"]))
        return total + sum(estimate_tokens(m["content"]) for m in thread["messages"])  # type: ignore[index]

    def append(self, thread_id: str, role: str, content: str) -> None:
        thread = self._thread(thread_id)
        messages: list[dict[str, str]] = thread["messages"]  # type: ignore[assignment]
        messages.append({"role": role, "content": content})
        keep = max(0, self.keep_messages)
        if self.context_tokens(thread_id) > self.threshold_tokens and len(messages) > keep:
            self._compact(thread, messages[: len(messages) - keep])
            thread["messages"] = messages[len(messages) - keep:] if keep else []

    def _compact(self, thread: dict[str, object], old: list[dict[str, str]]) -> None:
        facts: dict[str, str] = thread["facts"]  # type: ignore[assignment]
        for message in old:
            if message["role"] == "user":
                facts.update(extract_profile_updates(message["content"]))
        notes: list[str] = thread["notes"]  # type: ignore[assignment]
        notes.extend(_snippet(m) for m in old)
        del notes[: max(0, len(notes) - self.max_notes)]
        thread["summary"] = render_summary(facts, notes)
        thread["compactions"] = int(thread["compactions"]) + 1  # type: ignore[arg-type]

    def context(self, thread_id: str) -> dict[str, object]:
        thread = self.state.get(thread_id)
        if not thread:
            return {"messages": [], "summary": "", "compactions": 0}
        return {
            "messages": [dict(m) for m in thread["messages"]],  # type: ignore[union-attr]
            "summary": thread["summary"],
            "compactions": thread["compactions"],
        }

    def compaction_count(self, thread_id: str) -> int:
        thread = self.state.get(thread_id)
        return int(thread["compactions"]) if thread else 0  # type: ignore[arg-type]


# ---------------- Trả lời offline từ fact (dùng chung cho 2 agent) ----------------

FIELD_KEYWORDS = {
    "name": ("tên", "là ai"),
    "location": ("ở đâu", "nơi ở", "đang sống", "còn ở", "sống ở"),
    "profession": ("nghề", "làm gì", "công việc"),
    "response_style": ("style", "kiểu trả lời", "trả lời như thế nào", "cách trả lời"),
    "interests": ("quan tâm", "sở thích"),
    "favorite_drink": ("đồ uống", "uống gì"),
    "favorite_food": ("món ăn", "ăn gì"),
    "pet": ("nuôi", "thú cưng"),
}


def is_question_or_request(message: str) -> bool:
    """True nếu tin nhắn có ít nhất một câu hỏi / yêu cầu nhắc lại."""

    return any(_is_question(s) for s in split_sentences(message))


def requested_fields(message: str) -> list[str]:
    lowered = normalize_text(message).casefold()
    return [key for key, words in FIELD_KEYWORDS.items() if any(w in lowered for w in words)]


def answer_from_facts(message: str, facts: dict[str, str]) -> str:
    """Sinh câu trả lời xác định (deterministic) từ các fact agent đang có.

    - Câu hỏi/yêu cầu nhắc lại: trả lời từng field được hỏi; field chưa biết thì nói rõ là chưa biết
      (không bịa, không liệt kê giá trị cũ đã bị đính chính vì hồ sơ chỉ giữ giá trị mới nhất).
    - Câu kể: xác nhận ngắn các fact vừa ghi nhận.
    """

    fields = requested_fields(message) if is_question_or_request(message) else []
    if fields:
        parts = []
        for key in fields:
            value = facts.get(key)
            label = PROFILE_FIELDS.get(key, key)
            parts.append(f"- {label}: {value}" if value else f"- {label}: mình chưa có thông tin này.")
        return "\n".join(parts)
    learned = extract_profile_updates(message)
    if learned:
        return "Đã ghi nhận: " + "; ".join(f"{PROFILE_FIELDS.get(k, k)} = {v}" for k, v in learned.items()) + "."
    return "Đã ghi nhận."
