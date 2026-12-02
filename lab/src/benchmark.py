from __future__ import annotations

import json
import tempfile
import unicodedata
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from tabulate import tabulate

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config


@dataclass
class BenchmarkRow:
    agent_name: str
    agent_tokens_only: int
    prompt_tokens_processed: int
    recall_score: float
    response_quality: float
    memory_growth_bytes: int
    compactions: int


COLUMNS = (
    "Agent",
    "Agent tokens only",
    "Prompt tokens processed",
    "Cross-session recall",
    "Response quality",
    "Memory growth (bytes)",
    "Compactions",
)
_GAP_MARKERS = ("chưa có thông tin", "không biết", "không nhớ")


def load_conversations(path: Path) -> list[dict[str, Any]]:
    """Đọc dataset JSON (list conversation có `id`, `user_id`, `turns`, `recall_questions`)."""

    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("conversations", [])
    return list(data)


def _norm(text: str) -> str:
    return unicodedata.normalize("NFC", text or "").casefold()


def recall_points(answer: str, expected: list[str]) -> float:
    """1 nếu có đủ mọi chuỗi kỳ vọng, 0.5 nếu có một phần, 0 nếu không có (hoặc expected rỗng).

    So khớp sau khi chuẩn hoá Unicode NFC + casefold.
    """

    if not expected:
        return 0
    answer_n = _norm(answer)
    hits = sum(1 for item in expected if _norm(item) in answer_n)
    if hits == len(expected):
        return 1
    return 0.5 if hits else 0


def heuristic_quality(answer: str, expected: list[str]) -> float:
    """Điểm chất lượng heuristic 0–5 (KHÔNG phải đánh giá ngữ nghĩa của model thật).

    quality = 3 * recall_points
            + 1 nếu câu trả lời gọn (1–80 từ)
            + 1 nếu không có câu "chưa có thông tin / không biết" (không bỏ sót field được hỏi)
    Câu trả lời rỗng = 0.
    """

    text = (answer or "").strip()
    if not text:
        return 0.0
    score = 3 * recall_points(text, expected)
    if 1 <= len(text.split()) <= 80:
        score += 1
    if not any(marker in _norm(text) for marker in _GAP_MARKERS):
        score += 1
    return float(max(0.0, min(5.0, score)))


def run_agent_benchmark(agent_name: str, agent, conversations: list[dict[str, Any]], config) -> BenchmarkRow:
    """Chạy một agent trên cả suite theo giao thức chung.

    - Mỗi conversation: nạp toàn bộ turns vào training thread riêng, NGAY SAU ĐÓ hỏi từng câu recall,
      mỗi câu một thread mới chưa có message.
    - Agent chỉ nhận câu hỏi; `expected_contains` chỉ dùng trong hàm chấm.
    - Token / prompt / compactions cộng trên MỌI thread (training + recall).
    - Memory growth = tổng file_size(user) sau - trước, cho mọi user của suite.
    """

    users = list(dict.fromkeys(str(c["user_id"]) for c in conversations))
    size_before = {user: agent.memory_file_size(user) for user in users}
    threads: list[str] = []
    recall_scores: list[float] = []
    quality_scores: list[float] = []

    for index, conversation in enumerate(conversations):
        conv_id = str(conversation.get("id", f"conv-{index:02d}"))
        user_id = str(conversation["user_id"])
        train_thread = f"{agent_name}:{conv_id}:train"
        threads.append(train_thread)
        for turn in conversation.get("turns", []):
            agent.reply(user_id, train_thread, turn)

        for q_index, item in enumerate(conversation.get("recall_questions", [])):
            recall_thread = f"{agent_name}:{conv_id}:recall-{q_index}"
            threads.append(recall_thread)
            answer = agent.reply(user_id, recall_thread, item["question"])["response"]
            expected = list(item.get("expected_contains", []))
            recall_scores.append(recall_points(answer, expected))
            quality_scores.append(heuristic_quality(answer, expected))

    def average(values: list[float]) -> float:
        return round(sum(values) / len(values), 3) if values else 0.0

    return BenchmarkRow(
        agent_name=agent_name,
        agent_tokens_only=sum(agent.token_usage(t) for t in threads),
        prompt_tokens_processed=sum(agent.prompt_token_usage(t) for t in threads),
        recall_score=average(recall_scores),
        response_quality=average(quality_scores),
        memory_growth_bytes=sum(agent.memory_file_size(u) - size_before[u] for u in users),
        compactions=sum(agent.compaction_count(t) for t in threads),
    )


def format_rows(rows: list[BenchmarkRow]) -> str:
    """Bảng markdown với đủ 6 chỉ số."""

    table = [
        [r.agent_name, r.agent_tokens_only, r.prompt_tokens_processed, f"{r.recall_score:.3f}",
         f"{r.response_quality:.2f}", r.memory_growth_bytes, r.compactions]
        for r in rows
    ]
    return tabulate(table, headers=list(COLUMNS), tablefmt="github")


def run_suite(title: str, conversations: list[dict[str, Any]], config) -> str:
    """Chạy Baseline và Advanced trên cùng input, mỗi suite một thư mục state tạm sạch."""

    turns = sum(len(c.get("turns", [])) for c in conversations)
    questions = sum(len(c.get("recall_questions", [])) for c in conversations)
    rows = []
    with tempfile.TemporaryDirectory(prefix="day18-bench-") as tmp:
        suite_config = replace(config, state_dir=Path(tmp))
        for name, cls in (("Baseline", BaselineAgent), ("Advanced", AdvancedAgent)):
            agent = cls(suite_config, force_offline=True)
            rows.append(run_agent_benchmark(name, agent, conversations, suite_config))
    header = f"## {title}\n{len(conversations)} conversations / {turns} turns / {questions} recall questions\n"
    return header + "\n" + format_rows(rows) + "\n"


def main() -> None:
    """Chạy 2 suite Standard và Long-Context Stress, in bảng so sánh Baseline vs Advanced."""

    config = load_config(Path(__file__).resolve().parents[2])
    data_dir = config.data_dir
    standard = load_conversations(data_dir / "conversations.json")
    stress = load_conversations(data_dir / "advanced_long_context.json")

    print(f"Mode: offline | compact threshold = {config.compact_threshold_tokens} tokens, "
          f"keep = {config.compact_keep_messages} messages | estimator = ceil(chars/4)\n")
    print(run_suite("Standard benchmark", standard, config))
    print(run_suite("Long-Context Stress benchmark", stress, config))


if __name__ == "__main__":
    main()
