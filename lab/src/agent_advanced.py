from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from config import LabConfig, load_config
from memory_store import (
    CompactMemoryManager,
    UserProfileStore,
    answer_from_facts,
    estimate_tokens,
    extract_profile_updates,
)
from model_provider import build_chat_model


@dataclass
class AgentContext:
    user_id: str
    memory_path: str


class AdvancedAgent:
    """TODO CP3: implement Agent B / Advanced Agent.

    Required memory layers:
    1. within-session memory
    2. persistent `User.md`
    3. compact memory for long threads
    """

    def __init__(self, config: LabConfig | None = None, force_offline: bool = False) -> None:
        self.config = config or load_config()
        self.force_offline = force_offline
        self.profile_store = UserProfileStore(self.config.state_dir / "profiles")
        self.compact_memory = CompactMemoryManager(
            threshold_tokens=self.config.compact_threshold_tokens,
            keep_messages=self.config.compact_keep_messages,
        )
        self.thread_tokens: dict[str, int] = {}
        self.thread_prompt_tokens: dict[str, int] = {}
        # thread_id -> các khoá compact memory nội bộ (user_id + thread_id) để 2 user trùng tên thread không lẫn lịch sử.
        self._thread_keys: dict[str, set[str]] = {}

        # (Tuỳ chọn, bonus) bật live mode khi config cho phép, ví dụ:
        # if not force_offline and self.config.live_mode:
        #     self.langchain_agent = self._maybe_build_langchain_agent()
        self.langchain_agent = None

    def reply(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """Trả lời một lượt; trả dict có `response` (str), kèm `prompt_tokens`, `mode`.

        Live mode là bonus và chưa bật, nên luôn dùng đường offline xác định.
        """

        return self._reply_offline(user_id, thread_id, message)

    def token_usage(self, thread_id: str) -> int:
        return self.thread_tokens.get(thread_id, 0)

    def prompt_token_usage(self, thread_id: str) -> int:
        return self.thread_prompt_tokens.get(thread_id, 0)

    def memory_file_size(self, user_id: str) -> int:
        return self.profile_store.file_size(user_id)

    def compaction_count(self, thread_id: str) -> int:
        return sum(self.compact_memory.compaction_count(key) for key in sorted(self._thread_keys.get(thread_id, ())))

    @staticmethod
    def _memory_key(user_id: str, thread_id: str) -> str:
        return f"{user_id}::{thread_id}"

    def _reply_offline(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """Đường offline xác định, đúng thứ tự CP3:

        1. Trích fact ổn định từ tin nhắn (bỏ câu hỏi / nhiễu / xử lý correction).
        2. Ghi fact vào `User.md` (persistent, đọc lại được sau khi tạo instance mới).
        3. Append tin user vào compact memory của (user, thread).
        4. Đo prompt của lượt = User.md + summary + recent (đã gồm tin hiện tại, đếm 1 lần).
        5. Sinh câu trả lời từ hồ sơ bền vững.
        6. Append câu trả lời và cộng counter.
        """

        key = self._memory_key(user_id, thread_id)
        self._thread_keys.setdefault(thread_id, set()).add(key)

        updates = extract_profile_updates(message)
        self.profile_store.upsert_facts(user_id, updates)

        self.compact_memory.append(key, "user", message)
        prompt_tokens = self._estimate_prompt_context_tokens(user_id, key)
        response = self._offline_response(user_id, key, message)
        self.compact_memory.append(key, "assistant", response)

        self.thread_tokens[thread_id] = self.token_usage(thread_id) + estimate_tokens(message) + estimate_tokens(response)
        self.thread_prompt_tokens[thread_id] = self.prompt_token_usage(thread_id) + prompt_tokens
        return {"response": response, "prompt_tokens": prompt_tokens, "mode": "offline", "profile_updates": updates}

    def _estimate_prompt_context_tokens(self, user_id: str, thread_id: str) -> int:
        """Context của một lượt: hồ sơ `User.md` + summary của thread + các tin recent còn giữ.

        `thread_id` ở đây là khoá nội bộ (user::thread) của compact memory.
        Tin hiện tại đã nằm trong recent nên không cộng thêm lần nữa.
        """

        context = self.compact_memory.context(thread_id)
        total = estimate_tokens(self.profile_store.read_text(user_id))
        total += estimate_tokens(str(context["summary"]))
        total += sum(estimate_tokens(m["content"]) for m in context["messages"])  # type: ignore[union-attr]
        return total

    def _offline_response(self, user_id: str, thread_id: str, message: str) -> str:
        """Trả lời xác định từ hồ sơ bền vững.

        Hồ sơ chỉ giữ giá trị mới nhất của mỗi field (correction đã ghi đè), nên câu trả lời
        không liệt kê lẫn giá trị cũ. Không đọc đáp án benchmark.
        """

        facts = self.profile_store.read_facts(user_id)
        return answer_from_facts(message, facts)

    def _maybe_build_langchain_agent(self):
        """TUỲ CHỌN (bonus live mode) — bỏ qua được nếu chỉ làm offline.

        Wire a live agent with tools and compact middleware.

        High-level design:
        - `build_chat_model(self.config.model)` for the selected provider
        - `InMemorySaver` for short-term thread state
        - tool to read `User.md`
        - tool to write/edit `User.md`
        - dynamic prompt that injects profile memory
        - summarization middleware for long threads
        """

        raise NotImplementedError
