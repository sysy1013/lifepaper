# -*- coding: utf-8 -*-
"""core.workfile: 작업 파일 저장·불러오기 검증 + 학교 프리셋."""
import json

import pytest

from core.workfile import (
    FORBIDDEN_KEYS,
    WORKFILE_FORMAT,
    WorkfileError,
    build_workfile,
    clean_name,
    clean_str,
    normalize_preset,
    parse_workfile,
    preset_banned_words,
    preset_mask_words,
    snapshot_summary,
)


def _snap():
    return {
        "settings": {
            "major": "컴퓨터공학과",
            "mask_words_raw": "홍길동, 20301",
            "custom_words_raw": "○○학원",
            "auto_mask": True,
            "auto_polish": False,
            "neis_item": "교과 세특",
            "mask_exclude": ["사과"],
            "ignored_words": ["발표"],
        },
        "preset": {
            "school_names": ["한빛고", "한빛고등학교"],
            "banned_words": ["한빛축제"],
            "neis_item": "교과 세특",
            "len_unit": "글자 수 (공백 포함)",
            "target_len": 600,
        },
        "inputs": {
            "draft_subject": "정보",
            "performance_text": "잔반 데이터를 분석함.",
            "prev_year_text": "작년에 설문을 정리함.",
        },
        "results": {"draft_text": "데이터를 표로 정리함."},
        "activity": {"act_sec_in_club_activity": "코딩 동아리", "act_sec_draft_text_club": "초안"},
        "batch_drafts": [
            {"name": "김철수", "draft": "초안 A", "major": "", "notes": "메모", "error": ""},
        ],
    }


def test_roundtrip_keeps_whitelisted_values():
    data = build_workfile(_snap())
    out = parse_workfile(data)
    assert out["settings"]["major"] == "컴퓨터공학과"
    assert out["settings"]["auto_polish"] is False
    assert out["settings"]["mask_exclude"] == ["사과"]
    assert out["inputs"]["prev_year_text"] == "작년에 설문을 정리함."
    assert out["results"]["draft_text"] == "데이터를 표로 정리함."
    assert out["activity"]["act_sec_draft_text_club"] == "초안"
    assert out["batch_drafts"][0]["name"] == "김철수"
    assert out["batch_drafts"][0]["notes"] == "메모"
    assert out["preset"]["school_names"] == ["한빛고", "한빛고등학교"]
    assert out["preset"]["target_len"] == 600
    assert "학교 프리셋" in snapshot_summary(out)


def test_secrets_never_exported():
    snap = _snap()
    snap["GEMINI_API_KEY"] = "AIza-secret-value"
    snap["auth_ok"] = True
    snap["settings"]["api_key"] = "AIza-secret-value"
    snap["settings"]["model_name"] = "x"
    snap["inputs"]["app_password_input"] = "pw-secret"
    snap["_ai_call_meter"] = object()
    text = build_workfile(snap).decode("utf-8")
    assert "AIza-secret-value" not in text
    assert "pw-secret" not in text
    doc = json.loads(text)
    flat = json.dumps(doc, ensure_ascii=False)
    for k in FORBIDDEN_KEYS:
        assert f'"{k}"' not in flat


def test_unknown_keys_and_bad_types_dropped():
    doc = {
        "format": WORKFILE_FORMAT,
        "version": 1,
        "settings": {"major": 123, "auto_mask": "yes", "evil": "x", "mask_exclude": "notalist"},
        "inputs": {"input_text": ["list"], "__class__": "x", "performance_text": "ok"},
        "activity": {"act_sec_in_../../x": "bad", "act_sec_in_ok": 5, "act_sec_in_good": "fine"},
        "batch_drafts": [{"name": ""}, "str", {"name": "a", "draft": 1}],
        "results": {"draft_text": None},
    }
    out = parse_workfile(json.dumps(doc).encode())
    assert out["settings"] == {}
    assert out["inputs"] == {"performance_text": "ok"}
    assert out["activity"] == {"act_sec_in_good": "fine"}
    assert out["batch_drafts"] == [
        {"name": "a", "draft": "", "major": "", "row_major": "", "notes": "", "prev_year": "", "error": "", "polish_note": ""}
    ]
    assert out["results"] == {}


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\xff\xfe\x00bad",
        b"not json",
        b"[]",
        json.dumps({"format": "other", "version": 1}).encode(),
        json.dumps({"format": WORKFILE_FORMAT}).encode(),
        json.dumps({"format": WORKFILE_FORMAT, "version": 99}).encode(),
        json.dumps({"format": WORKFILE_FORMAT, "version": True}).encode(),
        b'{"format": "lifepaper-workfile", "version": 1, "x": NaN}',
    ],
    ids=["empty", "not-utf8", "not-json", "list", "other-format", "no-version", "future", "bool-version", "nan"],
)
def test_rejects_bad_files(data):
    with pytest.raises(WorkfileError):
        parse_workfile(data)


def test_rejects_deep_nesting():
    with pytest.raises(WorkfileError):
        parse_workfile(("[" * 200_000 + "]" * 200_000).encode())


def test_size_cap():
    big = b" " * 50 + json.dumps({"format": WORKFILE_FORMAT, "version": 1}).encode()
    with pytest.raises(WorkfileError):
        parse_workfile(big, max_bytes=40)


def test_strings_sanitized():
    doc = {
        "format": WORKFILE_FORMAT,
        "version": 1,
        "inputs": {"performance_text": "a" + chr(0x200B) + "b\x00c\r\nd" + chr(0xD800) + "e" + "x" * 40_000},
        "batch_drafts": [{"name": "[홍](javascript:x)<b>\n", "draft": "ok"}],
    }
    raw = json.dumps(doc).encode()  # \ud800은 JSON 이스케이프로 들어온다
    out = parse_workfile(raw)
    t = out["inputs"]["performance_text"]
    assert t.startswith("abc\nde")
    assert len(t) == 30_000
    assert out["batch_drafts"][0]["name"] == "홍javascript:xb"
    # 다시 내보내도 UTF-8로 인코딩된다(외톨이 서로게이트 없음)
    build_workfile(out)


def test_bom_accepted():
    data = chr(0xFEFF).encode("utf-8") + build_workfile(_snap())
    assert parse_workfile(data)["inputs"]["draft_subject"] == "정보"


def test_clean_helpers():
    assert clean_str(None) == ""
    assert clean_str(5) == ""
    assert clean_name("  김*철_수  ") == "김철수"


def test_preset_normalize_and_words():
    p = normalize_preset(
        {
            "school_names": "한빛고, 한빛고등학교\n한빛고",
            "banned_words": ["축제", "", 3, "축제"],
            "target_len": 5000,
            "neis_item": 7,
        }
    )
    assert p["school_names"] == ["한빛고", "한빛고등학교"]
    assert p["banned_words"] == ["축제"]
    assert p["target_len"] is None
    assert p["neis_item"] == ""
    assert normalize_preset({"target_len": True})["target_len"] is None
    assert normalize_preset({"target_len": 700})["target_len"] == 700
    assert preset_mask_words(p) == ["한빛고", "한빛고등학교"]
    assert preset_banned_words(p) == ["한빛고", "한빛고등학교", "축제"]
    assert normalize_preset(None)["school_names"] == []
