# -*- coding: utf-8 -*-
"""Streamlit 버전 간 AppTest 차이 흡수 (테스트 전용).

1.59–1.62: at.session_state = SafeSessionState → .filtered_state 속성 있음.
1.68+:     at.session_state = _AppTestSessionState 래퍼 → .filtered_state 없음,
           keys()/반복/in 이 이미 필터된(사용자 키 + key 있는 위젯) 보기.
"""


def state_keys(at) -> set:
    """AppTest 세션 상태의 사용자 키 집합(내부 키 제외)."""
    ss = at.session_state
    filtered = getattr(ss, "filtered_state", None)
    if filtered is not None:
        return set(filtered)
    return set(ss.keys())
