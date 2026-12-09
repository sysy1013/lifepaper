"""본교 지침이 켜져 있어도 그림(Part)이 요청에서 사라지지 않아야 한다."""
from core import guideleak, gemini


class _Part:
    def __init__(self, tag):
        self.tag = tag


def test_neutralize_keeps_non_str_parts():
    img = _Part("img")
    out = guideleak.neutralize_guide_markers(["## 제목", img, "본문"])
    assert isinstance(out, list)
    assert out[1] is img
    assert "##" not in out[0]


def test_neutralize_str_still_works():
    assert "##" not in guideleak.neutralize_guide_markers("a ## b")


def test_gemini_text_passes_images_with_guide_active(monkeypatch):
    img = _Part("img")
    seen = {}

    def fake_raw(model, prompt, max_attempts=3, *, model_name=None):
        seen["prompt"] = prompt
        return "ok"

    monkeypatch.setattr(gemini, "_gemini_text_raw", fake_raw)
    monkeypatch.setattr(guideleak, "active_guide", lambda: "지침 본문 예시 " * 50)
    monkeypatch.setattr(guideleak, "detect", lambda *a, **k: False)
    assert gemini._gemini_text(object(), [img, "지시문"]) == "ok"
    assert isinstance(seen["prompt"], list)
    assert seen["prompt"][0] is img
