# -*- coding: utf-8 -*-
"""core/activities 항목 사전 + core/gemini 창체·행특 초안 생성(모의 Gemini)."""
import pytest

from core import gemini
from core.activities import (
    ALL_RULE_IDS,
    CLUB_TYPE_REGULAR,
    CLUB_TYPE_SELF,
    CLUB_TYPE_SPORTS,
    SECTIONS,
    SELF_CLUB_LIMIT_CHARS,
    ActivityNotAllowed,
    applicable_rule_ids,
    check_draft,
    default_style_examples,
    effective_limit_chars,
    forbidden_hints,
    forbidden_rules,
    get_section,
    guide_lines,
    input_text_present,
    violation_lines,
)
from core.aitell import HUMANIZE_RULES, NATURAL_STYLE_RULES
from core.masking import build_mask_map
from core.rules import RULE_PATTERNS


# ── 항목 사전 ──
def test_section_registry_limits_match_2026_guide_p208():
    expected = {"autonomy": 500, "club": 500, "career": 500, "behavior": 300}
    assert {k: s.limit_chars for k, s in SECTIONS.items()} == expected
    for s in SECTIONS.values():
        assert s.limit_bytes == s.limit_chars * 3
        assert s.target_chars == int(s.limit_chars * 0.9)
        assert "p.208" in s.limit_source


def test_section_names_and_writers():
    assert SECTIONS["autonomy"].name == "자율·자치활동"
    assert SECTIONS["career"].writer == "학급 담임교사"
    assert SECTIONS["club"].writer == "해당 동아리 담당 교사"
    assert SECTIONS["behavior"].writer == "학급 담임교사"


@pytest.mark.parametrize(
    "alias,key",
    [
        ("autonomy", "autonomy"),
        ("자율·자치활동", "autonomy"),
        ("자율활동", "autonomy"),
        ("자율·자치활동 (500자)", "autonomy"),
        ("동아리활동 (500자)", "club"),
        ("진로활동 (700자)", "career"),  # 옛 라벨도 찾는다
        ("진로활동 (500자)", "career"),
        ("행동특성 및 종합의견", "behavior"),
        ("행동특성 및 종합의견 (300자)", "behavior"),
    ],
)
def test_get_section_aliases(alias, key):
    assert get_section(alias).key == key


def test_get_section_unknown_raises():
    with pytest.raises(KeyError):
        get_section("세특")


def test_every_section_has_required_input_and_sources():
    for s in SECTIONS.values():
        assert any(f.required for f in s.inputs)
        for r in forbidden_rules(s) + list(s.guide):
            assert "기재요령" in r.source and "p." in r.source


def test_forbidden_hints_common_items_present_in_all_sections():
    for key in SECTIONS:
        joined = "\n".join(forbidden_hints(key))
        for word in ("공인어학시험", "대회", "교외상", "논문", "특허", "해외", "부모", "장학", "대학명", "자격증", "학교명"):
            assert word in joined, (key, word)
        assert "p.18" in joined and "p.19" in joined


def test_forbidden_hints_section_specific():
    club = "\n".join(forbidden_hints("club"))
    assert "청소년단체" in club and "p.78" in club
    assert "학교스포츠클럽" in club and "자율동아리" in club and "30자" in club
    creative = "\n".join(forbidden_hints("autonomy"))
    assert "소논문" in creative and "p.82" in creative
    assert "외부기관" in creative and "p.80" in creative
    behavior = "\n".join(forbidden_hints("behavior"))
    assert "방과후학교" in behavior and "p.159" in behavior
    assert "영재교육" in behavior
    assert "외부기관" not in behavior  # 창체 공통 규칙은 행특에 넣지 않는다
    career = "\n".join(guide_lines("career"))
    assert "희망분야" in career and "p.85" in career


def test_inferred_rules_are_marked_in_hints():
    hints = forbidden_hints("club")
    inferred = [r for r in forbidden_rules("club") if r.inferred]
    assert inferred
    assert sum("추론" in h for h in hints) == len(inferred)


def test_applicable_rule_ids_cover_all_rule_patterns():
    ids = {r for *_x, r in RULE_PATTERNS}
    for key in SECTIONS:
        assert ids <= applicable_rule_ids(key)
    assert "thesis_record" in ALL_RULE_IDS


def test_club_type_limits():
    assert effective_limit_chars("club", {"club_type": CLUB_TYPE_REGULAR}) == 500
    assert effective_limit_chars("club", {"club_type": CLUB_TYPE_SELF}) == SELF_CLUB_LIMIT_CHARS == 30
    with pytest.raises(ActivityNotAllowed):
        effective_limit_chars("club", {"club_type": CLUB_TYPE_SPORTS})
    assert effective_limit_chars("career", {}) == 500


def test_input_text_present_ignores_club_type():
    assert not input_text_present("club", {"club_type": CLUB_TYPE_REGULAR})
    assert input_text_present("club", {"club_type": CLUB_TYPE_REGULAR, "activities": "수질 조사"})
    assert not input_text_present("autonomy", {"activities": "   "})


def test_check_draft_detects_rule_violations_style_and_limit():
    text = "서울대 교수의 특강을 듣고 토익 900점을 받는 데 참여했다. " + "가" * 600
    c = check_draft("career", text)
    words = {f["word"] for f in c["findings"]}
    assert any("서울대" in w for w in words)
    assert c["style_endings"]
    assert c["over_limit"] and c["limit_bytes"] == 1500
    lines = violation_lines(c)
    assert any("분량 초과" in l for l in lines)
    assert any("개조식" in l for l in lines)


def test_check_draft_clean_text_and_custom_words():
    c = check_draft("autonomy", "학급 회의에서 규칙 초안을 정리함.")
    assert c["findings"] == [] and not c["over_limit"] and violation_lines(c) == []
    c2 = check_draft("autonomy", "한빛제 준비를 맡음.", custom_words=["한빛제"])
    assert [f["word"] for f in c2["findings"]] == ["한빛제"]


def test_behavior_limit_is_300_chars_900_bytes():
    c = check_draft("behavior", "가" * 301)
    assert c["over_limit"] and c["limit_bytes"] == 900
    assert not check_draft("behavior", "가" * 300)["over_limit"]


def test_synthetic_style_examples_are_compliant_and_within_limit():
    for key, sec in SECTIONS.items():
        examples = default_style_examples(key)
        assert examples
        for ex in examples:
            c = check_draft(key, ex)
            assert c["findings"] == [] and c["style_endings"] == [] and not c["over_limit"], key


# ── 프롬프트 ──
def test_system_prompt_embeds_forbidden_hints_guide_and_style_rules():
    for key in SECTIONS:
        sp = gemini.build_activity_system_prompt(key, {})
        for h in forbidden_hints(key):
            assert h in sp
        for g in guide_lines(key):
            assert g in sp
        # 2026-12 AI 티 2차: 활동 프롬프트는 HUMANIZE_RULES만(NATURAL과 중복·충돌 → 상투어 목록은 HUMANIZE #4에 병합)
        assert HUMANIZE_RULES in sp and NATURAL_STYLE_RULES not in sp
        assert "개조식 명사형" in sp
        assert "지어내지 않는다" in sp


def test_self_club_prompt_has_30_char_rule():
    sp = gemini.build_activity_system_prompt("club", {"club_type": CLUB_TYPE_SELF})
    assert "자율동아리 특칙" in sp and "30자" in sp


def test_user_prompt_target_is_90_percent_and_only_given_inputs():
    up = gemini.build_activity_user_prompt(
        "autonomy", {"activities": "학급 회의 진행", "role": ""}, "", None
    )
    assert "약 450자" in up and "500자를 넘지 않음" in up
    assert "[활동 내용]\n학급 회의 진행" in up
    assert "[역할·임원]" not in up
    assert "[학생의 희망 진로/학과" not in up
    up2 = gemini.build_activity_user_prompt("behavior", {"traits": "성실"}, "간호", ["예시 문장임."])
    assert "약 270자" in up2 and "간호" in up2 and "[문체 참고 예시 1]" in up2


# ── 생성 (모의 Gemini) ──
class _Resp:
    def __init__(self, text):
        self.text = text


class _StubModel:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.prompts = []

    def generate_content(self, prompt, model_name=None):
        self.prompts.append(prompt)
        return _Resp(self.outputs.pop(0))


class _Factory:
    def __init__(self, outputs):
        self.model = _StubModel(outputs)
        self.system_prompts = []

    def __call__(self, api_key, system_instruction, temperature, *a, **k):
        self.system_prompts.append(system_instruction)
        return self.model


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr("core.gemini.time.sleep", lambda *a, **k: None)


CLEAN = "학급 회의에서 규칙 초안을 맡아 의견을 세 가지 안으로 정리함. 2학기에는 회의 진행을 자청함."
VIOLATING = "서울대 교수의 특강을 듣고 교외 경시대회에서 대상을 받음. 이후 발표에 참여했다."


def test_generate_clean_draft_single_call(monkeypatch):
    f = _Factory([CLEAN])
    monkeypatch.setattr("core.gemini._make_model", f)
    r = gemini.generate_activity_draft(
        "autonomy", {"activities": "학급 회의"}, "", None, "fake-key", auto_diversify=False
    )
    assert r["text"] == CLEAN and not r["repaired"] and r["violations"] == []
    assert len(f.model.prompts) == 1
    assert "p.19" in r["notice"] and r["ai_tell"]["notice"]
    assert "공인어학시험" in f.system_prompts[0]


def test_generate_violating_draft_triggers_one_repair(monkeypatch):
    f = _Factory([VIOLATING, CLEAN])
    monkeypatch.setattr("core.gemini._make_model", f)
    r = gemini.generate_activity_draft(
        "career", {"activities": "진로 특강"}, "의학", None, "fake-key", auto_diversify=False
    )
    assert r["repaired"] and r["text"] == CLEAN and r["violations"] == []
    assert len(f.model.prompts) == 2
    repair = f.model.prompts[1]
    assert "[1차 초안]" in repair and VIOLATING in repair
    assert "서울대" in repair and "개조식" in repair


def test_repair_happens_only_once_and_reports_remaining(monkeypatch):
    f = _Factory([VIOLATING, VIOLATING])
    monkeypatch.setattr("core.gemini._make_model", f)
    r = gemini.generate_activity_draft("club", {"activities": "수질 조사"}, "", None, "fake-key")
    assert r["repaired"] and r["violations"]
    assert len(f.model.prompts) == 2


def test_over_limit_triggers_repair(monkeypatch):
    long_text = ("수질 측정 일지를 관리함. " * 50).strip()  # 1,500Byte 초과
    f = _Factory([long_text, CLEAN])
    monkeypatch.setattr("core.gemini._make_model", f)
    r = gemini.generate_activity_draft("club", {"activities": "수질"}, "", None, "fake-key")
    assert r["repaired"] and "분량 초과" in f.model.prompts[1]
    assert not r["check"]["over_limit"]


def test_generated_text_is_cleaned_of_invisible_chars(monkeypatch):
    raw = "**학급** 회의" + chr(0x200B) + "에서 규칙을" + chr(0xA0) + "정리함." + chr(0xE0041)
    f = _Factory([raw])
    monkeypatch.setattr("core.gemini._make_model", f)
    r = gemini.generate_activity_draft("autonomy", {"activities": "회의"}, "", None, "fake-key")
    assert r["text"] == "학급 회의에서 규칙을 정리함."


def test_empty_inputs_raise_without_calling_gemini(monkeypatch):
    f = _Factory([])
    monkeypatch.setattr("core.gemini._make_model", f)
    with pytest.raises(ValueError):
        gemini.generate_activity_draft("career", {"activities": ""}, "", None, "fake-key")
    assert f.model.prompts == []


def test_sports_club_not_allowed_without_calling_gemini(monkeypatch):
    f = _Factory([])
    monkeypatch.setattr("core.gemini._make_model", f)
    with pytest.raises(ActivityNotAllowed):
        gemini.generate_activity_draft(
            "club", {"club_type": CLUB_TYPE_SPORTS, "activities": "피구"}, "", None, "fake-key"
        )
    assert f.model.prompts == []


def test_masked_wrapper_masks_inputs_and_restores_output(monkeypatch):
    mask_map = build_mask_map(["김하늘", "한빛고"])
    f = _Factory(["《비공개1》 학생이 회의를 이끎."])
    monkeypatch.setattr("core.gemini._make_model", f)
    r = gemini.generate_activity_draft_masked(
        "autonomy",
        {"activities": "김하늘이 한빛고 학급 회의를 이끎"},
        "한빛고 진학",
        ["김하늘 예시"],
        "fake-key",
        mask_map,
    )
    sent = f.model.prompts[0]
    assert "김하늘" not in sent and "한빛고" not in sent
    assert "《비공개" in sent
    restored_word = dict((t, w) for w, t in mask_map)["《비공개1》"]
    assert r["text"] == f"{restored_word} 학생이 회의를 이끎."
    # 복원으로 되살아난 마스킹 단어는 위반으로 보고한다
    assert any(restored_word in v for v in r["violations"])
