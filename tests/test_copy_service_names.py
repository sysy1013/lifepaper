# -*- coding: utf-8 -*-
"""사용자에게 보이는 안내·오류 문구에 내부 서비스명('Gemini')을 드러내지 않는다.

단, 개인정보가 외부 서버로 전송된다는 경고는 어디로 가는지 그대로 밝혀야 하므로
'Google Gemini API(외부 서버)' 문구를 유지한다(약화 금지).
"""
import ast
import os

from core import gemini, review, rulebook

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _app_constants() -> dict[str, str]:
    src = open(os.path.join(ROOT, "app.py"), encoding="utf-8").read()
    out = {}
    for node in ast.parse(src).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            t = node.targets[0]
            if isinstance(t, ast.Name):
                try:
                    v = ast.literal_eval(node.value)
                except Exception:
                    continue
                if isinstance(v, str):
                    out[t.id] = v
    return out


def test_no_key_message_plain_words():
    msg = _app_constants()["NO_KEY_MESSAGE"]
    assert "Gemini" not in msg and "API Key" not in msg
    assert "관리자" in msg


def test_report_trust_note_no_service_name():
    assert "Gemini" not in _app_constants()["REPORT_TRUST_NOTE"]


def test_privacy_send_warnings_keep_destination():
    c = _app_constants()
    assert "Google Gemini API(외부 서버)" in c["PRIVACY_SEND_WARNING"]
    assert "외부 서버(Google Gemini)" in c["SEND_TRUST_LINE"]
    assert "외부 서버(Google Gemini)" in c["SEND_TRUST_LINE_MASK_OFF"]


def test_error_messages_no_service_name():
    assert "Gemini" not in gemini._CREDIT_MESSAGE.split("(관리자:")[0]
    assert "크레딧" in gemini._CREDIT_MESSAGE
    assert "Gemini" not in review._JSON_FAIL_MESSAGE
    assert review.ai_failure_message(RuntimeError("boom")).startswith("AI 호출 실패")


def test_rulebook_titles_no_service_name():
    texts = []
    for v in vars(rulebook).values():
        if isinstance(v, (list, tuple)):
            for item in v:
                if isinstance(item, dict):
                    texts += [str(item.get("title", "")), str(item.get("summary", ""))]
        elif isinstance(v, dict):
            for item in v.values():
                if isinstance(item, dict):
                    texts += [str(item.get("title", "")), str(item.get("summary", ""))]
    assert texts and not [t for t in texts if "Gemini" in t]
