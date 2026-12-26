from pathlib import Path
import pytest
from schemas import LLMRequirementDraft
from services.llm_provider import DEFAULT_MODELS, extract_gemini_text


def draft(status, value):
    return LLMRequirementDraft(item="Login page", status=status, reason="Stated by client", clarification_needed=value)


def test_empty_clarification_is_accepted():
    assert draft("confirmed", "").clarification_needed == ""
    assert draft("confirmed", None).clarification_needed == ""
    assert "Login page" in draft("unclear", "").clarification_needed


def test_truncated_json_is_rejected():
    data = {"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": '{"a": '}]}}]}
    with pytest.raises(ValueError, match="truncated"):
        extract_gemini_text(data)


def test_default_model_and_brief_controls():
    assert DEFAULT_MODELS["gemini"] == "gemini-3.6-flash"
    html = Path(__file__).parents[1].joinpath("static/index.html").read_text(encoding="utf-8")
    for i in ("downloadPdfBtn", "syncBriefBtn", "versionNoteInput", "briefCharCount"):
        assert html.count(f'id="{i}"') == 1
