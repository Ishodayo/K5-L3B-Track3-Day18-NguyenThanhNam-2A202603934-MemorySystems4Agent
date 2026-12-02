from __future__ import annotations

import unicodedata
from dataclasses import replace
from pathlib import Path

import pytest

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config
from memory_store import estimate_tokens


def norm(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def make_config(tmp_path: Path):
    """Config cô lập cho test: state riêng trong tmp_path, ngưỡng compact nhỏ để nén xảy ra nhanh."""

    config = load_config()
    return replace(
        config,
        state_dir=tmp_path / "state",
        compact_threshold_tokens=120,
        compact_keep_messages=2,
        live_mode=False,
    )


@pytest.mark.cp5
def test_user_markdown_read_write_edit(tmp_path: Path) -> None:
    """User.md được tạo, cập nhật (correction) và sửa đúng một lần; đọc lại được từ instance mới."""

    agent = AdvancedAgent(make_config(tmp_path), force_offline=True)
    store = agent.profile_store
    assert store.read_text("khoa") == ""

    agent.reply("khoa", "t1", "Mình tên là Minh Khoa. Mình đang sống ở Cần Thơ.")
    path = store.path_for("khoa")
    assert path.exists() and path.name == "User.md"
    text = store.read_text("khoa")
    assert "name: Minh Khoa" in text and "location: Cần Thơ" in text

    # Correction ghi đè giá trị cũ, không để lại cả hai.
    agent.reply("khoa", "t1", "Mình không còn ở Cần Thơ nữa, giờ mình chuyển sang sống ở Vũng Tàu.")
    text = store.read_text("khoa")
    assert "location: Vũng Tàu" in text and "Cần Thơ" not in text

    # edit_text chỉ thay lần xuất hiện đầu, trả False khi không tìm thấy.
    store.write_text("khoa", "A và A")
    assert store.edit_text("khoa", "A", "B") is True
    assert store.read_text("khoa") == "B và A"
    assert store.edit_text("khoa", "không có", "x") is False
    assert store.file_size("khoa") == len("B và A".encode("utf-8"))

    # Hai user không dùng chung file, kể cả chỉ khác hoa/thường.
    assert store.path_for("Nam") != store.path_for("nam")


@pytest.mark.cp5
def test_compact_trigger(tmp_path: Path) -> None:
    """Thread dài phải compact: giữ đúng recent messages, summary giữ fact cũ, thread khác không bị ảnh hưởng."""

    agent = AdvancedAgent(make_config(tmp_path), force_offline=True)
    agent.reply("lan", "long", "Mình tên là Thu Lan. Mình làm data analyst.")
    filler = "Ghi chép về pipeline dữ liệu và các bước kiểm thử. " * 6
    for index in range(8):
        agent.reply("lan", "long", filler + str(index))

    assert agent.compaction_count("long") >= 2
    context = agent.compact_memory.context("lan::long")
    assert len(context["messages"]) == 2
    assert context["messages"][-2]["content"] == filler + "7"
    assert context["messages"][-1]["role"] == "assistant"
    summary = norm(str(context["summary"]))
    assert "thu lan" in summary and "data analyst" in summary
    assert estimate_tokens(str(context["summary"])) < 9 * estimate_tokens(filler)

    agent.reply("lan", "short", "Xin chào")
    assert agent.compaction_count("short") == 0


@pytest.mark.cp5
def test_cross_session_recall(tmp_path: Path) -> None:
    """Advanced nhớ qua instance + thread mới (kể cả sau correction và nhiễu); Baseline thì quên."""

    config = make_config(tmp_path)
    advanced = AdvancedAgent(config, force_offline=True)
    baseline = BaselineAgent(config, force_offline=True)
    lines = [
        "Em tên là Hoàng Minh. Em đang sống tại Hải Phòng và làm data scientist.",
        "Em không còn sống ở Hải Phòng nữa, giờ em ở Quy Nhơn.",
        "Đà Lạt chỉ là nơi đi họp tuần trước thôi.",
        "Frontend developer chỉ là câu đùa, nghề của em vẫn là data scientist.",
    ]
    for line in lines:
        advanced.reply("minh", "learn", line)
        baseline.reply("minh", "learn", line)

    question = "Em tên gì, đang ở đâu và làm nghề gì?"
    restarted = AdvancedAgent(config, force_offline=True)
    answer = norm(restarted.reply("minh", "fresh", question)["response"])
    assert "hoàng minh" in answer and "quy nhơn" in answer and "data scientist" in answer
    for wrong in ("hải phòng", "đà lạt", "frontend developer"):
        assert wrong not in answer

    # Baseline vẫn nhớ trong thread cũ nhưng quên ở thread mới, và không tạo User.md.
    assert "quy nhơn" in norm(baseline.reply("minh", "learn", question)["response"])
    assert "hoàng minh" not in norm(baseline.reply("minh", "fresh", question)["response"])
    assert baseline.memory_file_size("minh") == 0

    # User khác không thấy hồ sơ của Minh.
    other = norm(restarted.reply("khach", "fresh", question)["response"])
    assert "hoàng minh" not in other and "quy nhơn" not in other


@pytest.mark.cp5
def test_compact_reduces_prompt_load_on_long_thread(tmp_path: Path) -> None:
    """Trên thread dài, Advanced (compact) xử lý ít prompt hơn Baseline, nhưng vẫn nhớ fact đầu thread."""

    config = make_config(tmp_path)
    baseline = BaselineAgent(config, force_offline=True)
    advanced = AdvancedAgent(config, force_offline=True)
    first = "Mình tên là Quốc Bảo. Mình làm platform engineer."
    baseline.reply("bao", "long", first)
    advanced.reply("bao", "long", first)
    for index in range(30):
        text = ("Cập nhật dài về hệ thống giám sát và chi phí hạ tầng. " * 8) + str(index)
        baseline.reply("bao", "long", text)
        advanced.reply("bao", "long", text)

    assert advanced.compaction_count("long") > 0
    base_load = baseline.prompt_token_usage("long")
    adv_load = advanced.prompt_token_usage("long")
    assert 0 < adv_load < base_load / 2
    # Token hội thoại gần như bằng nhau: compact không làm "mất" lượt nào trong phép đếm.
    assert advanced.token_usage("long") > 0.9 * baseline.token_usage("long")

    answer = norm(advanced.reply("bao", "long", "Mình tên gì và làm nghề gì?")["response"])
    assert "quốc bảo" in answer and "platform engineer" in answer
