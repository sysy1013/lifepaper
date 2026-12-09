# -*- coding: utf-8 -*-
"""같은 어미 반복: 문체 점검(core.rules)과 AI 티 점검(core.aitell)이 같은 고칠 방법을 준다.

예전 문체 점검은 '~보임·~드러남·~기름으로 다양화'를 권했는데, 이 셋은 AI 티 점검이
상투 어미로 잡는 꼴이라 두 점검이 서로 반대 조언을 했다.
"""
from core import aitell, rules

REPEAT = "실험을 설계함. 결과를 정리함. 자료를 조사함. 발표를 준비함. 보고서를 작성함. 토론에 참여함."


def _rule_hint():
    issues, msgs = rules._check_repeated_endings(REPEAT)
    assert issues and msgs
    return issues[0], msgs[0]


def test_rules_hint_matches_aitell_hint():
    issue, msg = _rule_hint()
    assert aitell.ENDING_REPEAT_HINT in msg
    assert aitell.ENDING_REPEAT_HINT in issue.values()
    found = [f for f in aitell._ending_findings(aitell._sentences(REPEAT)) if f["kind"] == "repeated_ending"]
    assert found and found[0]["hint"] == aitell.ENDING_REPEAT_HINT


def test_rules_hint_does_not_recommend_stock_endings():
    issue, msg = _rule_hint()
    blob = msg + " ".join(str(v) for v in issue.values())
    for stock in ("~보임", "~드러남", "~기름"):
        assert stock not in blob
