# -*- coding: utf-8 -*-
"""그림 Part가 섞인 요청이 본교 지침 ON/OFF·지침 유출 재시도·폴백 모델까지 끝까지 Part 그대로 가는지.

실제 API는 부르지 않는다: google-genai Client를 기록용 가짜로 바꾼다(mock client).
직전 버그: 지침 ON일 때 neutralize_guide_markers가 list 요청을 str()로 뭉개 그림이 빠졌다.
"""
import pytest

from core import gemini, guideleak, schoolguide

GUIDE = (
    "# 공통\n"
    "본교는 세특에 학생의 탐구 과정과 변화를 반드시 구체적으로 적도록 안내하고 있다.\n"
    "본교 교사는 수상 실적을 세특에 옮겨 적지 않는다.\n"
)
IMG = (b"\xff\xd8\xff\xe0fakejpeg", "image/jpeg")
PDF = (b"%PDF-1.4 fake", "application/pdf")


class _Resp:
    def __init__(self, text):
        self.text = text


def _install(monkeypatch, script):
    """script: 호출마다 돌려줄 응답(문자열) 또는 던질 예외. 호출 기록을 담은 list를 돌려준다."""
    calls: list[dict] = []
    queue = list(script)

    class _Models:
        def generate_content(self, model=None, contents=None, config=None):
            calls.append({"model": model, "contents": contents})
            item = queue.pop(0) if queue else "빈 칸 없음"
            if isinstance(item, BaseException):
                raise item
            return _Resp(item)

    class _Client:
        def __init__(self, api_key=None, **kw):
            self.models = _Models()

    monkeypatch.setattr(gemini.genai, "Client", _Client)
    monkeypatch.setattr("core.gemini.time.sleep", lambda *a, **k: None)
    gemini.clear_client_cache()
    return calls


@pytest.fixture
def guide_on(monkeypatch):
    """본교 지침 켜짐: 합성 지침만 쓴다(private/ 실제 지침은 읽지 않음)."""
    monkeypatch.setattr(schoolguide, "load_guide", lambda: GUIDE)
    guideleak.clear_cache()
    with schoolguide.activated(schoolguide.GuideContext(enabled=True)):
        assert guideleak.active_guide()
        yield
    guideleak.clear_cache()


@pytest.fixture
def guide_off(monkeypatch):
    monkeypatch.setattr(schoolguide, "load_guide", lambda: GUIDE)
    with schoolguide.activated(schoolguide.GuideContext(enabled=False)):
        assert guideleak.active_guide() == ""
        yield


def _media(contents):
    """contents에서 글(str)이 아닌 것(그림·PDF Part)."""
    return [p for p in contents if not isinstance(p, str)]


def _assert_parts(contents, expected):
    assert isinstance(contents, list), "요청이 문자열로 뭉개졌다(그림 유실)"
    media = _media(contents)
    assert len(media) == len(expected)
    for part, (data, mime) in zip(media, expected):
        assert part.inline_data.data == data
        assert part.inline_data.mime_type == mime


# ── 전사(transcribe) ──
@pytest.mark.parametrize("mode", ["guide_on", "guide_off"])
def test_transcribe_keeps_parts(monkeypatch, request, mode):
    request.getfixturevalue(mode)
    calls = _install(monkeypatch, ["국어: 시를 읽고 감상문을 씀."])
    out = gemini.transcribe_images_with_gemini([IMG, PDF], "key")
    assert out == "국어: 시를 읽고 감상문을 씀."
    assert len(calls) == 1
    _assert_parts(calls[0]["contents"], [IMG, PDF])
    assert isinstance(calls[0]["contents"][-1], str)  # 지시문은 맨 끝 글


@pytest.mark.parametrize("mode", ["guide_on", "guide_off"])
def test_transcribe_with_context_tail_keeps_parts(monkeypatch, request, mode):
    request.getfixturevalue(mode)
    calls = _install(monkeypatch, ["[이어짐] 실험 결과를 정리함."])
    gemini.transcribe_images_with_gemini([IMG], "key", context_tail="과학: 앞 장 끝 ## 줄")
    contents = calls[0]["contents"]
    _assert_parts(contents, [IMG])
    assert isinstance(contents[0], str) and "앞 장 문맥" in contents[0]
    if mode == "guide_on":
        assert "##" not in contents[0]  # 지침 표식 무력화는 글에만 적용


# ── 대조(verify, JSON) ──
@pytest.mark.parametrize("mode", ["guide_on", "guide_off"])
def test_verify_keeps_parts_and_masks_text(monkeypatch, request, mode):
    request.getfixturevalue(mode)
    reply = '[{"transcript": "《비공개1》는", "image": "《비공개1》은", "note": "조사"}]'
    calls = _install(monkeypatch, [reply])
    out = gemini.verify_transcription_with_gemini(
        [IMG], "홍길동는 실험함.", "key", [("홍길동", "《비공개1》")]
    )
    assert out == [{"transcript": "홍길동는", "image": "홍길동은", "note": "조사"}]
    contents = calls[0]["contents"]
    _assert_parts(contents, [IMG])
    text = "\n".join(p for p in contents if isinstance(p, str))
    assert "홍길동" not in text and "《비공개1》" in text


# ── 지침 유출 재시도 · JSON 파싱 재시도 · 폴백 모델 ──
def test_guide_leak_retry_keeps_parts(monkeypatch, guide_on):
    calls = _install(monkeypatch, ["<school_guidelines> 국어: 시", "국어: 시를 읽음."])
    out = gemini.transcribe_images_with_gemini([IMG], "key")
    assert out == "국어: 시를 읽음."
    assert len(calls) == 2
    for c in calls:
        _assert_parts(c["contents"], [IMG])
    assert calls[1]["contents"][-1] == guideleak.RETRY_LINE


def test_verify_json_reparse_keeps_parts(monkeypatch, guide_on):
    calls = _install(monkeypatch, ["JSON 아님", "[]"])
    assert gemini.verify_transcription_with_gemini([IMG], "국어: 시", "key") == []
    assert len(calls) == 2
    for c in calls:
        _assert_parts(c["contents"], [IMG])


@pytest.mark.parametrize("mode", ["guide_on", "guide_off"])
def test_fallback_model_keeps_parts(monkeypatch, request, mode):
    request.getfixturevalue(mode)
    calls = _install(monkeypatch, [TimeoutError("request timed out"), "국어: 폴백 결과."])
    out = gemini.transcribe_images_with_gemini([IMG], "key")
    assert out == "국어: 폴백 결과."
    assert len(calls) == 2 and calls[0]["model"] != calls[1]["model"]
    for c in calls:
        _assert_parts(c["contents"], [IMG])


def test_retry_prompt_and_prompt_text_keep_parts():
    part = object()
    retry = guideleak.retry_prompt((part, "지시"))
    assert retry[0] is part and retry[-1] == guideleak.RETRY_LINE
    assert guideleak._prompt_text([part, "가", "나"]) == "가\n나"
