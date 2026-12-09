# -*- coding: utf-8 -*-
"""이름 탐지 구멍 보강: 성 없는 두 글자 이름+'학생', '홍길동이는', 별명, 성·이름 사이 공백,
조사가 붙은 이름(에게는·께서·한테·처럼). 일반 낱말 오탐이 늘지 않는지도 함께 본다."""
import pytest

from core.masking import apply_mask, build_mask_map, detect_pii, find_context_names


@pytest.mark.parametrize(
    "text,name",
    [
        ("지우 학생은 실험을 설계함. 지우는 결과를 정리함.", "지우"),
        ("하은 학생이 발표함.", "하은"),
        ("홍길동이는 조장을 맡음. 홍길동이가 보고서를 씀.", "홍길동"),
        ("홍 길동 학생은 성실함.", "홍 길동"),
        ("이름: 김 민준", "김 민준"),
        ("김민준에게는 어려운 과제였으나 김민준께서 끝까지 해냄.", "김민준"),
        ("박서준한테 도움을 받음. 박서준처럼 노력함.", "박서준"),
    ],
)
def test_name_gap_detected(text, name):
    assert name in detect_pii([text])


def test_spaced_name_also_masks_joined_form():
    text = "홍 길동 학생은 성실함. 홍길동은 발표함."
    found = detect_pii([text])
    assert "홍 길동" in found and "홍길동" in found
    masked = apply_mask(text, build_mask_map(found))
    assert "길동" not in masked


@pytest.mark.parametrize(
    "text,nick",
    [
        ("친구들 사이에서 '꼬마박사'라는 별명으로 불림.", "꼬마박사"),
        ("별명이 '짱구'인 학생으로 친구들과 잘 어울림.", "짱구"),
        ("「걸어다니는 사전」이라는 별명을 얻음.", "걸어다니는 사전"),
    ],
)
def test_nickname_detected(text, nick):
    assert nick in detect_pii([text])


def test_context_names_see_new_forms():
    assert "지우" in find_context_names(["지우 학생은 성실함. 지우가 발표함."])
    assert "홍 길동" in find_context_names(["홍 길동 학생은 성실함."])


@pytest.mark.parametrize(
    "text",
    [
        # 'OO 학생' 앞 일반어 + 같은 낱말의 조사 꼴
        "모든 학생이 참여함. 다른 학생은 우리 학생과 함께함. 우리는 모두가 노력함.",
        "해당 학생은 일부 학생과 협력함. 일부는 발표하고 해당는 없음.",
        "많은 학생이 좋은 학생은 같은 학생과 어울림. 같은 결과를 얻음.",
        "과학 학생 과학은 수학 학생 수학은 영어 학생 영어는 친구 학생 친구는 또래 학생 또래가",
        # 성씨 글자 + 공백 + 두 글자 + 학생 (관형사·수사)
        "전 학년 학생이 참여함. 이 모든 학생이 한 모둠 학생으로 활동함.",
        # 별명 없는 따옴표
        "'광합성'이라는 주제로 탐구함. \"우리 동네 지도\" 만들기에 참여함.",
        # 3자 일반어 + 새 조사
        "전문가처럼 설명함. 박물관보다 넓음. 주인공에게는 어려움.",
    ],
)
def test_no_new_false_positives(text):
    assert detect_pii([text]) == []
