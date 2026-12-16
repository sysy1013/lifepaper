# -*- coding: utf-8 -*-
"""'AI 티' 문체 점검 (교사용 퇴고 도우미, 순수 로직·결정적, API 불필요).

목적: AI 초안에서 흔히 보이는 상투 표현·같은 어미 반복·균일한 문장 길이·되풀이되는 어구를
찾아 교사가 직접 고쳐 쓸 지점을 알려 준다. 판별기 회피 도구가 아니며, 점수는 '퇴고가 필요한
정도'의 대략적 지표일 뿐 AI 작성 여부 판정이 아니다.
근거: 2026 기재요령 p.19 — AI 생성 자료를 서술형 항목에 그대로 입력 금지, 윤문 보조로 쓰면
최종 입력 전 교사가 허위·과장 여부와 유의사항 준수를 확인해야 한다.

같은 상투 표현 목록(STOCK_PHRASES)을 생성 프롬프트의 NATURAL_STYLE_RULES와 공유한다.
"""

import re
import statistics
from collections import Counter

# (정규식, 표시 라벨, 허용 횟수) — 허용 횟수를 넘으면 지적한다.
# 0 = 한 번만 나와도 지적, 1 = 두 번째부터 지적.
STOCK_PHRASES: tuple[tuple[str, str, int], ...] = (
    (r"이를\s?통해", "이를 통해", 0),
    (r"이러한\s?(?:경험|활동|과정)을\s?(?:통해|바탕으로)", "이러한 경험을 통해", 0),
    (r"함양", "~함양", 0),
    (r"역량을\s?(?:기름|키움|길렀|키웠|기르는|키우는)", "~역량을 기름", 0),
    (r"하는\s?모습을\s?보(?:임|여|였)", "~하는 모습을 보임", 1),
    (r"성장함(?=[.\s]|$)", "'성장함' 종결", 1),
    (r"다양한", "다양한", 1),
    (r"적극적(?:으로|인)", "적극적으로", 1),
    (r"돋보(?:임|였|이는)", "돋보임", 1),
    (r"인상적(?:임|이었|인)", "인상적임", 0),
    (r"깊이\s?있는", "깊이 있는", 1),
    (r"한층\s?더", "한층 더", 0),
    (r"뿐만\s?아니라", "뿐만 아니라", 0),
    (r"(?:^|[.\s])(?:또한|더불어|나아가)(?=[\s,])", "또한/더불어/나아가 (접속어)", 1),
    (r"(?:^|[.\s])(?:첫째|둘째|셋째)(?=[\s,])", "첫째/둘째 나열 틀", 0),
    (r"귀감", "귀감", 0),
    (r"남다(?:른|르게|름)", "남다른", 0),
    # AI 초안에 자주 나오는 결론·평가 틀
    (r"계기가\s?(?:되|됨|됐)", "~하는 계기가 됨", 0),
    (r"에\s?그치지\s?않고", "~에 그치지 않고", 0),
    (r"중요성을\s?(?:깨닫|깨달|느끼|느낌|느꼈|인식)", "~의 중요성을 깨달음", 0),
    (r"통찰(?:력)?", "통찰(력)", 0),
    (r"엿볼\s?수\s?있", "엿볼 수 있음", 0),
    (r"이해를\s?(?:심화|넓히|넓혔|넓힘|깊게|깊혔|깊힘|높임|높였)", "이해를 심화함", 0),
    (r"(?:학업|탐구|문제\s?해결|자기\s?주도(?:적)?\s?학습|의사\s?소통|협업)\s?(?:역량|능력)", "학업·탐구 역량", 0),
    (r"보여\s?(?:줌|주었|준|주는)", "~을 보여줌", 0),
    (r"탁월(?:한|함|하게)", "탁월함", 0),
    (r"뛰어난", "뛰어난", 1),
    (r"주도적(?:으로|인)", "주도적으로", 1),
    # 평가어처럼 쓰이는 필러 부사 (사실을 덧붙이지 않고 문장만 매끈하게 만드는 말)
    (r"일목요연", "일목요연하게", 0),
    (r"체계적(?:으로|인|임)", "체계적으로", 0),
    (r"심도\s?있", "심도 있는", 0),
    (r"유기적(?:으로|인)", "유기적으로", 0),
    (r"효과적(?:으로|인)", "효과적으로", 1),
    (r"종합적(?:으로|인)", "종합적으로", 1),
    (r"창의적(?:으로|인)", "창의적으로", 1),
    # 평가 부사 묶음 (사실 없이 평가만 얹는 말) — 묶어서 2번째부터 지적
    (
        r"구체적으로|명확(?:히|하게)|바르게|정확(?:히|하게)|꼼꼼(?:히|하게)|끝까지|스스로|"
        r"다각도로|면밀(?:히|하게)|철저(?:히|하게)",
        "평가 부사(구체적으로/명확히/정확히 등)",
        1,
    ),
    # 덕목 이름을 붙여 '보임' — 행동 대신 덕목명만 적은 문장
    (
        r"(?:유연함|꼼꼼함|책임감|성실함|성실성|끈기|배려심|협동심|인내심|탐구심|적극성|주도성)"
        r"(?:을|를|이|가)?\s?(?:보임|보여|보였|드러냄|드러남|발휘함|발휘하)",
        "덕목명+보임(책임감을 보임 등)",
        0,
    ),
    # 덕목명 + 발휘·실천·보여 ('리더십을 발휘함', '공동체 의식을 실천함', '배려를 보여')
    (
        r"(?:리더십|공동체\s?의식|배려|협력)(?:을|이|를)?\s?(?:발휘|실천|보여)",
        "덕목명+발휘(리더십을 발휘함 등)",
        0,
    ),
    # 도입 정형구 ('~에 관심을 가지고', '흥미를 느껴', '궁금증이 생겨')
    (
        r"(?:관심|흥미|호기심|궁금증)(?:을|이)\s?(?:가지|갖|느끼|느껴|품|생겨)",
        "관심을 가짐(도입 정형구)",
        0,
    ),
    # 세특 사실 문장에 한 번은 자연스럽다(입력 근거 연결). 두 번째부터 지적 — 앞 문장 되풀이 신호.
    (r"바탕으로", "~을 바탕으로", 1),
    (r"열정|열의", "열정/열의", 0),
    # 어미 대체어가 새 틱이 된 말 (한 번은 괜찮고 두 번째부터 지적)
    (r"눈에\s?띔|눈에\s?띄었", "눈에 띔", 1),
    (r"이끎", "이끎", 1),
    # 추상 한자어 동사 (생기부 사실 서술에 어울리지 않는 큰 말)
    (
        r"(?:조망|고찰|모색|제고|체화|내면화|확립)(?:함|하[는고며여였]|했)",
        "추상 한자어 동사(조망함/고찰함 등)",
        0,
    ),
    # 뜻이 겹치는 동사 둘 겹쳐 쓰기('분석하고 검토함', '이해하고 파악함')
    (
        "|".join(
            rf"{a}하(?:고|며|여)\s?{b}(?:함|하|했)"
            for grp in (("이해", "파악"), ("분석", "검토", "고찰"), ("탐구", "탐색"), ("정리", "요약"))
            for a in grp
            for b in grp
            if a != b
        ),
        "동사 겹쳐쓰기(분석하고 검토함 등)",
        0,
    ),
)

# 입력 자료에 같은 말이 없으면 쓰지 않을 평가 부사·정도 수식어.
# (정규식, 근거로 볼 어간) — 어간이 입력 자료(공백 제거)에 있으면 근거 있음으로 본다.
GROUNDED_MODIFIERS: tuple[tuple[str, str], ...] = (
    (r"구체적으로", "구체적"),
    (r"명확(?:히|하게)", "명확"),
    (r"바르게", "바르"),
    (r"정확(?:히|하게)", "정확"),
    (r"꼼꼼(?:히|하게)", "꼼꼼"),
    (r"끝까지", "끝까지"),
    (r"스스로", "스스로"),
    (r"다각도로", "다각도"),
    (r"면밀(?:히|하게)", "면밀"),
    (r"철저(?:히|하게)", "철저"),
    (r"미세한", "미세"),
    (r"세밀(?:한|하게|히)", "세밀"),
    (r"정밀(?:한|하게|히)", "정밀"),
    (r"정량적(?:으로|인)?", "정량"),
    (r"심층적(?:으로|인)?", "심층"),
    # 변화 서사 표지: '변화·성장'/'관심 변화' 칸이 비었는데 '처음에는 ~했으나 점차 ~함'을 지어낸 흔적.
    # 어간이 '|'로 여럿이면 하나라도 입력에 있으면 근거 있음으로 본다.
    (r"처음(?:에는|엔)", "처음"),
    (r"점차|차츰|점점", "점차|차츰|점점"),
    (r"변화(?:함|했|를\s?보)", "변화"),
)
_MODIFIER_RES = tuple((re.compile(p), tuple(stem.split("|"))) for p, stem in GROUNDED_MODIFIERS)


def ungrounded_modifiers(draft: str, source: str | None) -> list[str]:
    """초안에 있지만 입력 자료(source)에는 없는 평가 부사·정도 수식어(나온 순서, 중복 없음).

    source가 비면 판단할 근거가 없으므로 빈 목록을 돌려준다.
    """
    src = re.sub(r"\s", "", source or "")
    if not src or not (draft or "").strip():
        return []
    hits: list[tuple[int, str]] = []
    for rx, stems in _MODIFIER_RES:
        if any(s in src for s in stems):
            continue
        hits += [(m.start(), m.group()) for m in rx.finditer(draft)]
    out: list[str] = []
    for _pos, word in sorted(hits):
        if word not in out:
            out.append(word)
    return out

# 마지막 문장이 이런 꼴이면 '요약·덕담형 맺음'으로 본다.
_PLATITUDE_RE = re.compile(
    r"앞으로(?:의)?|기대(?:됨|가\s?됨|되는|를\s?모음)|발전\s?가능성|성장\s?가능성|무한한|밝은\s?미래|"
    r"귀감이\s?됨|잠재력"
)

# 문장 분리: 한글·닫는 괄호 뒤 마침표/물음표/느낌표 + (공백|끝), 또는 줄바꿈
_SENT_SPLIT_RE = re.compile(r"(?<=[가-힣)\]'\"])[.!?](?=\s|$)|\n+")
_WORD_RE = re.compile(r"[가-힣A-Za-z0-9]+")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT_RE.split(text or "") if s and s.strip()]


# 같은 어미 반복 고칠 방법 — core.rules(문체 점검)와 AI 티 점검이 같은 기준을 쓴다.
# '~보임'·'~드러남'·'~기름'으로 돌려 막으면 상투 어미(AI 티)가 되므로 권하지 않는다.
ENDING_REPEAT_HINT = "일부 문장은 입력 자료의 동사(조사함·만듦·물음·고침 등)로 맺거나 두 문장을 하나로 합치기"

# 종결 어미 다양성 기준(하나로 관리) — 생성·다듬기 프롬프트(core.gemini.ENDING_RULES),
# 로컬 점검(core.endings.ending_variety_reason → needs_polish·validate_polish)이 모두 이 값을 쓴다.
ENDING_MAX_RUN = 1  # 같은 끝말 연속 허용 수(1 = 이웃 문장 같은 끝말 금지)
ENDING_MAX_SHARE = 0.25  # 한 끝말이 전체 문장에서 차지할 수 있는 비율
ENDING_MIN_CAP = 2  # 문장이 적어도 같은 끝말 2번까지는 허용(3번부터 지적)
ENDING_SHARE_MIN_SENTS = 3  # 몰림은 문장이 이 수 이상일 때 본다
ENDING_MIN_KINDS = 4  # 문장이 ENDING_KINDS_MIN_SENTS개 이상이면 서로 다른 끝말 수 하한
ENDING_KINDS_MIN_SENTS = 5


def ending_cap(n: int) -> int:
    """문장 n개에서 같은 끝말을 쓸 수 있는 최대 횟수: max(2, n×25%)."""
    return max(ENDING_MIN_CAP, int(n * ENDING_MAX_SHARE))


# 묶어서 셀 상투적 복합 어미 (그 밖에는 마지막 한 글자: '정리함'·'답함' → '함')
_COMPOUND_ENDINGS = ("드러남", "성장함", "돋보임", "보임", "기름", "키움", "보여줌", "눈에띔")


def _ending(sentence: str) -> str:
    """문장의 종결 어미 키(예: '보임', '드러남', '함', '임', '눈에띔')."""
    words = _WORD_RE.findall(sentence)
    if not words:
        return ""
    last = words[-1]
    if "".join(words[-2:]).endswith("눈에띔"):  # '~한 점이 눈에 띔'은 띄어 써도 한 어미로 센다
        return "눈에띔"
    for c in _COMPOUND_ENDINGS:
        if last.endswith(c):
            return c
    return last[-1]


def _finding(kind: str, title: str, detail: str, hint: str, count: int, weight: int, examples=()):
    return {
        "kind": kind,
        "title": title,
        "detail": detail,
        "hint": hint,
        "count": count,
        "weight": weight,
        "examples": list(examples),
    }


def _stock_findings(text: str) -> list[dict]:
    out = []
    for pattern, label, allowed in STOCK_PHRASES:
        hits = [m.group().strip() for m in re.finditer(pattern, text)]
        if len(hits) > allowed:
            out.append(
                _finding(
                    "stock_phrase",
                    f"상투 표현 「{label}」",
                    f"「{label}」 {len(hits)}회",
                    f"「{label}」 대신 실제로 한 행동·만든 결과·관찰한 장면을 그대로 적기",
                    len(hits),
                    min(3 * (len(hits) - allowed), 9),
                    hits[:3],
                )
            )
    return out


def _ending_findings(sents: list[str]) -> list[dict]:
    ends = [e for e in (_ending(s) for s in sents) if e]
    if len(ends) < 3:
        return []
    top, cnt = Counter(ends).most_common(1)[0]
    ratio = cnt / len(ends)
    # 한 글자 어미('함'·'임')는 개조식에서 흔하므로 4회·50% 이상, 복합 어미는 3회·40% 이상
    min_cnt, min_ratio = (3, 0.4) if len(top) >= 2 else (4, 0.5)
    if cnt < min_cnt or ratio < min_ratio:
        return []
    return [
        _finding(
            "repeated_ending",
            "같은 어미 반복",
            f"같은 어미 {cnt}회 반복: 「~{top}」 ({cnt}/{len(ends)}문장)",
            ENDING_REPEAT_HINT,
            cnt,
            min(4 + 2 * (cnt - min_cnt), 14),
            [s[-20:] for s in sents if _ending(s) == top][:3],
        )
    ]


def _length_findings(sents: list[str]) -> list[dict]:
    if len(sents) < 4:
        return []
    lengths = [len(s) for s in sents]
    mean = statistics.mean(lengths)
    if mean == 0:
        return []
    cv = statistics.pstdev(lengths) / mean
    ratio = max(lengths) / max(min(lengths), 1)
    # 변동계수 0.2 미만, 또는 0.25 미만이면서 최장/최단이 1.8배 미만(긴 문장·짧은 문장 대비가 없음)
    if not (cv < 0.2 or (cv < 0.25 and ratio < 1.8)):
        return []
    return [
        _finding(
            "uniform_length",
            "문장 길이가 고름",
            f"{len(sents)}문장 평균 {mean:.0f}자, 변동계수 {cv:.2f}, 최장/최단 {ratio:.1f}배",
            "짧은 관찰 문장과 과정을 풀어 쓴 긴 문장을 섞어 리듬 바꾸기",
            len(sents),
            8,
            [],
        )
    ]


def _opening_findings(sents: list[str]) -> list[dict]:
    firsts = [w[0] for w in (_WORD_RE.findall(s) for s in sents) if w]
    if len(firsts) < 3:
        return []
    top, cnt = Counter(firsts).most_common(1)[0]
    if cnt < 3:
        return []
    return [
        _finding(
            "repeated_opening",
            "같은 첫 어절 반복",
            f"「{top}」(으)로 시작하는 문장 {cnt}개",
            "문장 첫머리를 시간·장면·대상 등으로 바꿔 병렬 나열 느낌 줄이기",
            cnt,
            min(3 * (cnt - 2), 9),
            [top],
        )
    ]


# 문장 구조 획일: 연결어미('~며', '~면서', '~하고', '~하여', '~해') 개수로 문장 꼴을 0/1/2+로 본다.
_CLAUSE_RE = re.compile(r"(?:며|면서|하고|하여|해)$")  # ~며(읽으며·나누며 포함)
_CLAUSE_EXCLUDE = ("위해", "통해", "대해", "의해", "관해", "인해")
# 장면 틀 첫머리: '~시간에', '~에서'(활동에서·과정에서 포함)로 여는 문장
_FRAME_OPEN_RE = re.compile(r"(?:에서|시간에)$")


def _clause_shape(sentence: str) -> int:
    words = _WORD_RE.findall(sentence)
    n = sum(1 for w in words if _CLAUSE_RE.search(w) and not w.endswith(_CLAUSE_EXCLUDE))
    return min(n, 2)


def _clause_shape_findings(sents: list[str]) -> list[dict]:
    """한 문장 꼴(연결어미 1개 또는 2개 이상)이 4문장 이상 중 75% 이상, 장면 틀 첫머리 3문장 이상.

    연결어미 없는 짧은 문장이 고른 경우(개조식 사실 나열)는 길이 점검이 맡으므로 여기서는 보지 않는다.
    """
    out = []
    if len(sents) >= 4:
        shapes = [_clause_shape(s) for s in sents]
        top, cnt = Counter(shapes).most_common(1)[0]
        if top >= 1 and cnt / len(shapes) >= 0.75:
            label = "~하며 ~함" if top == 1 else "~하며 ~하고 ~함"
            out.append(
                _finding(
                    "uniform_shape",
                    "문장 구조가 고름",
                    f"{len(sents)}문장 중 {cnt}문장이 「{label}」 꼴(연결어미 {top}{'개 이상' if top == 2 else '개'})",
                    "몇 문장은 연결어미 없이 한 사실만 짧게 쓰고, 과정이 이어지는 곳만 이어 쓰기",
                    cnt,
                    6,
                    [s[:20] for s, sh in zip(sents, shapes) if sh == top][:3],
                )
            )
    frames = []
    for s in sents:
        words = _WORD_RE.findall(s)[:2]
        hit = next((w for w in words if _FRAME_OPEN_RE.search(w)), None)
        if hit:
            frames.append(" ".join(words[: words.index(hit) + 1]))
    if len(frames) >= 3:
        out.append(
            _finding(
                "frame_opening",
                "장면 틀로 여는 문장 반복",
                f"「~에서」·「~시간에」로 시작하는 문장 {len(frames)}개",
                "장소·시간 틀은 처음 한 번만 쓰고, 다음 문장은 행동이나 대상으로 바로 시작하기",
                len(frames),
                min(3 * (len(frames) - 2), 9),
                frames[:3],
            )
        )
    return out


# 나열식 문장 구조: '~함. ~함. ~함.'처럼 짧은 단문을 이음 없이 늘어놓은 글.
# 생성 프롬프트의 [문장 구성 원칙](core.gemini.SENTENCE_FLOW_RULES)과 같은 기준을 쓴다.
LIST_SHORT_CHARS = 30  # 공백 포함 이 글자 수 이하이면서 연결 어미가 없으면 '단문'
LIST_SHORT_RUN = 3  # 단문이 이만큼 연달아 나오면 나열식
LIST_MEAN_MIN = 40  # 문장이 LIST_MIN_SENTS개 이상인데 평균 길이가 이보다 짧으면 나열식
LIST_MIN_SENTS = 5
LIST_STYLE_HINT = "짧은 두 문장을 '~하고', '~하며', '~한 뒤'로 이어 한 문장으로 써 보세요(사실은 그대로)"
# 낱말 끝 연결 어미·이음구(~하며·~하고·~한 뒤·~하기 위해·~을 바탕으로·~하도록 등)
_LINK_RE = re.compile(
    r"(?:며|면서|고|여|어서|아서|해서|해|뒤|후|위해|바탕으로|써|자|는데|지만|으나|도록|려고|다가|거나)$"
)


def _has_link(sentence: str) -> bool:
    words = _WORD_RE.findall(sentence)
    return any(_LINK_RE.search(w) for w in words[:-1])


def list_style_metrics(text_or_sents) -> dict:
    """{n, mean, run} — 문장 수, 평균 길이(공백 포함), 이음 없는 단문 최장 연속 수."""
    sents = _sentences(text_or_sents) if isinstance(text_or_sents, str) else list(text_or_sents)
    lengths = [len(s) for s in sents]
    run = best = 0
    for s in sents:
        run = run + 1 if len(s) <= LIST_SHORT_CHARS and not _has_link(s) else 0
        best = max(best, run)
    return {
        "n": len(sents),
        "mean": statistics.mean(lengths) if lengths else 0.0,
        "run": best,
    }


def _list_style_findings(sents: list[str]) -> list[dict]:
    m = list_style_metrics(sents)
    short_mean = m["n"] >= LIST_MIN_SENTS and m["mean"] < LIST_MEAN_MIN
    short_run = m["run"] >= LIST_SHORT_RUN
    if not (short_mean or short_run):
        return []
    detail = f"{m['n']}문장 평균 {m['mean']:.0f}자"
    if short_run:
        detail += f", 이음 없는 짧은 문장 {m['run']}개가 연달아 나옴"
    return [
        _finding(
            "list_style",
            "짧은 문장 나열",
            detail,
            LIST_STYLE_HINT,
            m["n"],
            8,
            [s for s in sents if len(s) <= LIST_SHORT_CHARS][:3],
        )
    ]


# 같은 이음말(연결 어미·이음구) 반복: 한 글에서 같은 꼴을 LINK_REPEAT_MAX번 넘게 쓰면 지적.
LINK_REPEAT_MAX = 2
_LINK_FORMS: tuple[tuple[str, str], ...] = (
    (r"(?:하|으|되|이)?며$|면서$", "~하며"),
    (r"하고$", "~하고"),
    (r"(?:한|은|난|된)\s?(?:뒤|후)$", "~한 뒤"),
    (r"위해$", "~하기 위해"),
    (r"바탕으로$", "~을 바탕으로"),
    (r"(?:하여|해서)$", "~하여"),
    (r"통해$", "~을 통해"),
)
_LINK_FORM_RES = tuple((re.compile(p), label) for p, label in _LINK_FORMS)
LINK_REPEAT_HINT = "같은 이음말을 되풀이하지 말고 '~하고', '~한 뒤', '~하기 위해', '~을 바탕으로'처럼 돌려 쓰기"


def link_form_counts(text: str) -> dict[str, int]:
    """이음말 꼴별 사용 횟수(낱말 끝 기준, '~한 뒤'는 두 어절)."""
    counts: Counter = Counter()
    for s in _sentences(text or ""):
        words = _WORD_RE.findall(s)[:-1]  # 마지막 낱말은 종결이라 제외
        pairs = [" ".join(words[i : i + 2]) for i in range(len(words) - 1)]
        for rx, label in _LINK_FORM_RES:
            pool = pairs if label == "~한 뒤" else words
            counts[label] += sum(1 for w in pool if rx.search(w))
    return {k: v for k, v in counts.items() if v}


def _link_repeat_findings(text: str) -> list[dict]:
    over = sorted(
        ((label, n) for label, n in link_form_counts(text).items() if n > LINK_REPEAT_MAX),
        key=lambda x: -x[1],
    )
    if not over:
        return []
    label, n = over[0]
    return [
        _finding(
            "repeated_link",
            "같은 이음말 반복",
            f"「{label}」 {n}회" + (f" 외 {len(over) - 1}종" if len(over) > 1 else ""),
            LINK_REPEAT_HINT,
            n,
            min(2 * (n - LINK_REPEAT_MAX), 6),
            [label for label, _n in over],
        )
    ]


# 항목별(창체) 상투어 — ai_tell_report(category=...)로 받은 항목에서만 본다.
# (정규식, 표시 라벨, 허용 횟수)
CATEGORY_STOCK: dict[str, tuple[tuple[str, str, int], ...]] = {
    "autonomy": (
        (r"공동체\s?의식", "공동체 의식", 0),
        (r"솔선수범", "솔선수범", 0),
        (r"학급\s?분위기를", "학급 분위기를 ~", 0),
        (r"구성원(?:들)?(?:과|을)\s?(?:배려|화합)", "구성원과 화합·배려", 0),
        (r"봉사\s?정신", "봉사 정신", 0),
    ),
    "club": (
        (r"부원(?:들)?과\s?협력하여", "부원들과 협력하여", 0),
        (r"성실히\s?참여", "성실히 참여", 0),
        (r"탐구\s?의지", "탐구 의지", 0),
        (r"열의를\s?가지고", "열의를 가지고", 0),
    ),
    "career": (
        (r"꿈을\s?(?:구체화|키움|키워)", "꿈을 구체화함", 0),
        (r"진로\s?(?:역량|의식|성숙)", "진로 역량·의식", 0),
        (r"진로를\s?(?:설계|구체화)함", "진로를 구체화함", 0),
        (r"시야를\s?넓", "시야를 넓힘", 0),
        (r"관심을\s?(?:확장|넓)", "관심을 확장함", 0),
    ),
}


def category_key(category: str | None) -> str | None:
    """항목 이름('자율·자치활동'·'동아리활동'·'진로활동'·'autonomy' 등)을 CATEGORY_STOCK 키로."""
    c = (category or "").strip()
    if not c:
        return None
    if c in CATEGORY_STOCK:
        return c
    if "행동" in c or "세특" in c:
        return None
    if "자율" in c or "자치" in c:
        return "autonomy"
    if "동아리" in c:
        return "club"
    if "진로" in c:
        return "career"
    return None


def _category_stock_findings(text: str, category: str | None) -> list[dict]:
    key = category_key(category)
    if not key:
        return []
    out = []
    for pattern, label, allowed in CATEGORY_STOCK[key]:
        hits = [m.group().strip() for m in re.finditer(pattern, text)]
        if len(hits) > allowed:
            out.append(
                _finding(
                    "category_stock",
                    f"항목 상투어 「{label}」",
                    f"「{label}」 {len(hits)}회",
                    "덕목·의미를 선언하지 말고 맡은 일·바꾼 것·만든 것을 그대로 적기",
                    len(hits),
                    min(3 * (len(hits) - allowed), 9),
                    hits[:3],
                )
            )
    return out


# 진로 맺음: 마지막 문장이 진로·학과로 끝맺는데 입력 자료에 그 말이 없음
_CAREER_TAIL_RE = re.compile(r"진로|희망\s?분야|관련\s?학과|전공|(?<!과)학과(?=\s?(?:진학|에|로|를|의))")
_MAJOR_SUFFIX_RE = re.compile(r"(?:학과|학부|계열|과)$")


def _major_terms(major: str | None) -> list[str]:
    out: list[str] = []
    for w in _WORD_RE.findall(major or ""):
        for t in (w, _MAJOR_SUFFIX_RE.sub("", w)):
            if len(t) >= 2 and t not in out:
                out.append(t)
    return out


def _career_tail_findings(sents: list[str], source: str | None, major: str | None = None) -> list[dict]:
    """마지막 문장에 진로·희망 분야·학과·전공(또는 희망 진로 핵심어)이 있고 입력 자료에 근거가 없으면 지적.

    source가 None이면 근거를 판단할 수 없으므로 보지 않는다.
    """
    if source is None or len(sents) < 2:
        return []
    last = sents[-1]
    src = re.sub(r"\s", "", source)
    terms = [m.group() for m in _CAREER_TAIL_RE.finditer(last)]
    terms += [t for t in _major_terms(major) if t in last]
    ungrounded = [t for t in terms if re.sub(r"\s", "", t) not in src]
    if not ungrounded:
        return []
    return [
        _finding(
            "career_closing",
            "진로로 끝맺음",
            f"마지막 문장이 「{ungrounded[0]}」(으)로 진로를 엮어 맺는데 입력 자료에 근거가 없음",
            "진로 연결은 학생이 진로와 이어 한 행동이 자료에 있을 때만 쓰고, 마지막 문장은 실제 활동 사실로 끝내기",
            1,
            6,
            [last[-30:]],
        )
    ]


# 입력 복붙: 초안이 입력 자료 문장을 n어절 연속 그대로 옮긴 곳.
# 교사 관찰 메모는 사실 문장을 그대로 써도 되므로 느슨하게(n+2어절) 본다.
_LOOSE_SOURCE_HINTS = ("교사", "관찰", "메모")


def source_copy(draft: str, sources: dict[str, str] | None, n: int = 6) -> list[tuple[str, str]]:
    """초안이 입력 자료(라벨→본문)와 n어절 이상 연속으로 같은 곳 [(라벨, 어구)] (나온 순서, 중복 없음).

    교사 관찰·메모 라벨은 n+2어절부터 본다. 이어지는 겹침은 가장 긴 한 구간으로 묶는다.
    """
    words = _WORD_RE.findall(draft or "")
    out: list[tuple[str, str]] = []
    for label, src in (sources or {}).items():
        if not (src or "").strip():
            continue
        k = n + 2 if any(h in str(label) for h in _LOOSE_SOURCE_HINTS) else n
        grams = _word_ngrams(src, k)
        if not grams:
            continue
        i = 0
        while i <= len(words) - k:
            if tuple(words[i : i + k]) in grams:
                j = i + k
                while j < len(words) and tuple(words[j - k + 1 : j + 1]) in grams:
                    j += 1
                item = (str(label), " ".join(words[i:j]))
                if item not in out:
                    out.append(item)
                i = j
            else:
                i += 1
    return out


def cross_section_overlap(texts: dict[str, str] | None, n: int = 3) -> list[tuple[str, str, str]]:
    """항목(자율·동아리·진로 등) 초안끼리 n어절 연속으로 겹치는 어구 [(항목A, 항목B, 어구)].

    같은 틀·같은 문장을 여러 항목에 돌려 쓴 흔적을 찾는다(순수 함수, UI 연결 없음).
    짧은 기능어 n-gram 오탐을 줄이려 모든 어절이 2글자 이상인 것만 본다.
    """
    items = [(k, _word_ngrams(v, n)) for k, v in (texts or {}).items() if (v or "").strip()]
    out: list[tuple[str, str, str]] = []
    for i, (ka, ga) in enumerate(items):
        for kb, gb in items[i + 1 :]:
            for g in sorted(ga & gb):
                if all(len(w) >= 2 for w in g):
                    out.append((ka, kb, " ".join(g)))
    return out


def _source_copy_findings(text: str, sources: dict[str, str] | None) -> list[dict]:
    hits = source_copy(text, sources)
    if not hits:
        return []
    return [
        _finding(
            "source_copy",
            "입력 문장 그대로 옮김",
            f"입력 자료와 6어절 이상 같은 곳 {len(hits)}곳({', '.join(dict.fromkeys(lb for lb, _ in hits))})",
            "입력 문장을 그대로 옮긴 곳 — 행동·대상만 남기고 새로 쓰기",
            len(hits),
            min(4 * len(hits), 8),
            [ph[:30] for _lb, ph in hits[:3]],
        )
    ]


def _ngram_findings(text: str) -> list[dict]:
    words = _WORD_RE.findall(text)
    out = []
    for n, min_count in ((3, 2), (2, 3)):
        grams = Counter(tuple(words[i : i + n]) for i in range(len(words) - n + 1))
        reps = [(" ".join(g), c) for g, c in grams.items() if c >= min_count and all(len(w) >= 2 for w in g)]
        if n == 2:
            # 3-gram으로 이미 잡힌 어구의 부분은 빼서 중복 지적을 막는다
            covered = " ".join(f for f in (x["examples"][0] for x in out) if f)
            reps = [(g, c) for g, c in reps if g not in covered]
        reps.sort(key=lambda gc: (-gc[1], gc[0]))
        for g, c in reps[:3]:
            out.append(
                _finding(
                    "repeated_ngram",
                    "되풀이되는 어구",
                    f"「{g}」 {c}회",
                    "같은 어구는 한 번만 쓰고, 두 번째부터는 구체적인 대상이나 행동으로 바꾸기",
                    c,
                    min(2 * c, 8),
                    [g],
                )
            )
    return out


# 반복 명사구: 한 문장 안(또는 이웃 두 문장)에 같은 '명사+조사' 어절이 두 번 이상 나오는 꼴.
# 예) '오차 원인을 스스로 되짚어 보며 오차 원인을 분석함' — 입력 두 곳을 그대로 합친 흔적.
# 조사는 명사 뒤에서만 쓰이는 것으로 좁히고(은/는/도는 동사 관형형과 헷갈려 뺌),
# 어간 끝이 용언처럼 보이면(하·되·지 등) 빼서 오탐을 줄인다.
_NP_TOKEN_RE = re.compile(r"^([가-힣]{2,}?)(에서|으로|을|를|이|가|의|에|로|과|와)$")
_NP_VERBISH_TAIL = ("하", "되", "지", "게", "고", "며", "서", "어", "아", "히", "기")
# 한 문장에 두 번 나와도 자연스러운 말(교과·학과명, 수업 맥락 기본어).
REPEAT_NP_ALLOW = frozenset(
    {
        "국어", "수학", "영어", "과학", "사회", "역사", "한국사", "도덕", "윤리", "물리", "물리학",
        "화학", "생명과학", "지구과학", "생물", "지리", "경제", "정치", "음악", "미술", "체육",
        "기술", "가정", "정보", "한문", "문학", "독서", "작문", "화법", "통계", "기하", "미적분",
        "학생", "학생들", "친구", "친구들", "모둠", "조원", "모둠원", "교사", "선생님", "수업", "활동",
        "학과", "전공", "과목", "교과", "자신", "서로", "스스",
    }
)


def _np_items(sentence: str) -> list[tuple[str, str, str]]:
    """문장의 (명사 어간, 조사, 바로 앞 어절) 목록. 앞 어절은 '오차 원인'처럼 구 표시용."""
    words = _WORD_RE.findall(sentence)
    out = []
    for i, w in enumerate(words):
        m = _NP_TOKEN_RE.match(w)
        if not m:
            continue
        stem = m.group(1)
        if stem in REPEAT_NP_ALLOW or stem.endswith(_NP_VERBISH_TAIL):
            continue
        out.append((stem, m.group(2), words[i - 1] if i else ""))
    return out


def _repeats(items: list[tuple[str, str, str]]) -> list[str]:
    """한 목록 안에서 같은 '명사+조사' 어절 또는 같은 '앞 어절+명사'가 두 번 이상 나온 구."""
    out: list[str] = []
    for stem in dict.fromkeys(s for s, _j, _p in items):
        occ = [(j, p) for s, j, p in items if s == stem]
        if len(occ) < 2:
            continue
        same_josa = len({j for j, _ in occ}) < len(occ)
        prevs = [p for _, p in occ if p]
        same_prev = len(prevs) >= 2 and len(set(prevs)) < len(prevs)
        if not (same_josa or same_prev):
            continue  # '자료를 … 자료의'처럼 조사도 앞말도 다르면 넘긴다
        if same_prev:
            top = Counter(prevs).most_common(1)[0][0]
            out.append(f"{top} {stem}")
        else:
            out.append(stem)
    return out


ADJ_NOUN_MIN_LEN = 3  # 이웃 문장 '같은 명사+같은 조사' 반복은 3자 이상 명사만 본다(1-2자는 흔해 오탐).


def _source_covers(stem: str, text: str, source: str | None) -> bool:
    """입력 자료에 그 명사가 초안에 나온 횟수 이상 있으면 입력을 따른 반복으로 본다."""
    if not source:
        return False
    src = re.sub(r"\s+", "", source)
    return src.count(stem) >= re.sub(r"\s+", "", text).count(stem)


def repeated_noun_phrases(text: str, source: str | None = None) -> list[str]:
    """한 문장 안, 또는 이웃 두 문장에 걸쳐 되풀이된 명사구(나온 순서, 중복 없음).

    이웃 문장은 오탐을 줄이려 두 경우만 본다.
      - 앞 어절까지 같은 2어절 구('실험 결과')
      - 3자 이상 명사가 같은 조사로 다시 나온 경우('당량점을 찾아냄. … 당량점을 결정함')
        — 입력 자료(source)에 그 명사가 초안 횟수 이상 있으면 입력을 따른 것으로 보고 넘긴다.
    """
    per = [_np_items(s) for s in _sentences(text)]
    found: list[str] = []
    for items in per:
        for ph in _repeats(items):
            if ph not in found:
                found.append(ph)
    for a, b in zip(per, per[1:]):
        pa = {f"{p} {s}" for s, _j, p in a if p and p not in REPEAT_NP_ALLOW}
        for s, _j, p in b:
            ph = f"{p} {s}"
            if p and ph in pa and ph not in found and s not in found:
                found.append(ph)
        na = {(s, j) for s, j, _p in a if len(s) >= ADJ_NOUN_MIN_LEN}
        for s, j, _p in b:
            if (s, j) not in na or s in found or any(f.endswith(" " + s) for f in found):
                continue
            if _source_covers(s, text, source):
                continue
            found.append(s)
    return found


def _repeated_np_findings(text: str, source: str | None = None) -> list[dict]:
    hits = repeated_noun_phrases(text, source)
    if not hits:
        return []
    return [
        _finding(
            "repeated_np",
            "같은 명사구 반복",
            f"한 문장·이웃 문장에서 되풀이된 명사구 {len(hits)}곳: 「{'」, 「'.join(hits[:3])}」",
            "같은 명사구는 한 번만 쓰고, 입력 두 곳에서 겹친 내용이면 한 서술로 합치기"
            "(예: '오차 원인을 되짚어 보며 오차 원인을 분석함' → '오차 원인을 되짚어 분석함'). "
            "이웃 문장이 같은 사실을 다시 말하면 한 문장으로 합치기",
            len(hits),
            min(4 * len(hits), 8),
            hits[:3],
        )
    ]


# 역량형 맺음: 역량·능력 등을 주어로 한 평가 문장, 앞 문장들을 묶어 평가·요약하는 문장.
_CAPSTONE_RE = re.compile(
    r"(?:역량|능력|자질|면모|자세|소양)(?:이|가|을|를|도)?\s?"
    r"(?:잘\s?|크게\s?|뚜렷이\s?)?(?:드러남|드러났|돋보임|보임|엿보임|나타남|확인됨|길러짐|향상됨|발휘함|갖춤)"
    r"|(?:원리|개념|의미|중요성|필요성|가치|본질)(?:을|를)\s?(?:[가-힣]+\s)?"
    r"(?:이해함|깨달음|인식함|체득함|파악함)"
)
_SUMMARY_OPEN_RE = re.compile(r"^(?:이를\s?통해|이\s?과정에서|이러한\s?(?:경험|활동|과정)|이상의|종합하면)")


def _capstone_findings(sents: list[str]) -> list[dict]:
    if len(sents) < 2:
        return []
    last = sents[-1]
    m = _CAPSTONE_RE.search(last) or _SUMMARY_OPEN_RE.search(last)
    if not m:
        return []
    return [
        _finding(
            "summary_closing",
            "역량형·요약형 맺음",
            f"마지막 문장이 「{m.group().strip()}」 류로 앞 내용을 묶어 평가함",
            "마지막 요약·평가 문장은 지우고 입력 자료의 마지막 사실이나 가장 구체적인 장면으로 끝내기"
            "(빈자리를 새 내용으로 채우지 않기)",
            1,
            10,
            [last[-30:]],
        )
    ]


def _word_ngrams(text: str, n: int) -> set[tuple[str, ...]]:
    words = _WORD_RE.findall(text or "")
    return {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}


# 생성 프롬프트의 '문체 대조 예시'(형식만 참고, 낱말·소재 사용 금지). 과학 외 소재로 둔다.
# (피할 문장, 고친 문장)
STYLE_CONTRAST_PAIRS: tuple[tuple[str, str], ...] = (
    (
        "배구 수업에 적극적으로 참여하며 협동심과 책임감을 보임.",
        "리시브가 자주 흔들리자 쉬는 시간마다 벽에 공을 받아 올리는 연습을 반복함.",
    ),
    (
        "합창 활동을 통해 음악적 표현력과 협업 역량이 드러남.",
        "알토 파트가 박자를 놓치는 마디를 찾아 그 부분만 따로 맞춰 보자고 제안함.",
    ),
    (
        "토론에서 논리적 사고력을 바탕으로 자신의 주장을 명확히 전달함.",
        "반론 시간에 상대 측 통계의 조사 시점을 짚어 질문함.",
    ),
    (
        "작품 제작 과정에서 창의적인 발상과 꼼꼼함을 보이며 완성도 높은 결과물을 만들어 냄.",
        "구도가 답답하다는 조원 의견을 듣고 인물을 화면 왼쪽으로 옮겨 다시 그림.",
    ),
)


STYLE_CONTRAST_BLOCK = (
    "[문체 대조 예시 — 형식만 참고, 낱말·소재 사용 금지. 실제 초안은 입력 자료의 사실로만 쓴다]\n"
    + "\n".join(f"- 피할 문장: {bad}\n  고친 문장: {good}" for bad, good in STYLE_CONTRAST_PAIRS)
)


# 창체 항목별 문체 대조 예시 (활동 프롬프트 전용). 키는 core.activities.SECTIONS의 key.
STYLE_CONTRAST_PAIRS_BY_SECTION: dict[str, tuple[tuple[str, str], ...]] = {
    "autonomy": (
        (
            "학급 부반장으로서 책임감 있게 학급을 이끌며 공동체 의식을 보임.",
            "청소 구역이 자주 비자 당번표를 요일별로 다시 짜서 게시함.",
        ),
    ),
    "career": (
        (
            "진로 탐색 활동을 통해 자신의 적성을 이해하고 진로를 구체화함.",
            "직업 인터뷰 질문지를 쓰다가 근무 시간 항목을 따로 묻기로 바꿈.",
        ),
    ),
    "club": (
        (
            "부원들과 협력하여 탐구 활동에 성실히 참여하며 탐구 의지를 보임.",
            "측정값이 조마다 달라 같은 컵으로 다시 재자고 제안함.",
        ),
    ),
}


def style_contrast_block(section: str | None) -> str:
    """항목별 문체 대조 예시 블록(창체 자율·동아리·진로). 해당 항목 예시가 없으면 ""."""
    pairs = STYLE_CONTRAST_PAIRS_BY_SECTION.get(category_key(section) or "", ())
    if not pairs:
        return ""
    return (
        "[이 항목의 문체 대조 예시 — 형식만 참고, 낱말·소재 사용 금지. 실제 초안은 입력 자료의 사실로만 쓴다]\n"
        + "\n".join(f"- 피할 문장: {bad}\n  고친 문장: {good}" for bad, good in pairs)
    )


def _all_contrast_pairs():
    yield from STYLE_CONTRAST_PAIRS
    for pairs in STYLE_CONTRAST_PAIRS_BY_SECTION.values():
        yield from pairs


def example_overlap(text: str, source: str | None = None, n: int = 4) -> list[str]:
    """출력이 문체 대조 예시 문장(세특 공용 + 창체 항목별)과 n어절 연속으로 겹치는 어구(베낌 의심).

    입력 자료(source)에도 같은 어구가 있으면 베낀 것이 아니므로 뺀다.
    """
    grams = _word_ngrams(text, n)
    if not grams:
        return []
    ex = set()
    for bad, good in _all_contrast_pairs():
        ex |= _word_ngrams(bad, n) | _word_ngrams(good, n)
    hit = grams & ex
    if source:
        hit -= _word_ngrams(source, n)
    return sorted(" ".join(g) for g in hit)


def _example_copy_findings(text: str, source: str | None = None) -> list[dict]:
    hits = example_overlap(text, source)
    if not hits:
        return []
    return [
        _finding(
            "example_copy",
            "문체 예시 베낌 의심",
            f"프롬프트 문체 예시와 겹치는 어구 {len(hits)}곳",
            "예시 문장의 낱말·소재를 지우고 입력 자료의 사실로만 다시 쓰기",
            len(hits),
            8,
            hits[:3],
        )
    ]


def _closing_findings(sents: list[str]) -> list[dict]:
    if len(sents) < 2:
        return []
    last = sents[-1]
    m = _PLATITUDE_RE.search(last)
    if not m:
        return []
    return [
        _finding(
            "platitude_closing",
            "덕담·요약형 맺음",
            f"마지막 문장이 「{m.group()}」 류의 일반적 맺음",
            "마지막 문장은 전망·칭찬 대신 관찰된 마지막 변화나 구체적 장면으로 끝내기",
            1,
            6,
            [last[-30:]],
        )
    ]


# 개조식 생기부 문장에서 실제로 어색한 번역투·피동 패턴 (약한 가중치).
# (정규식, 표시 라벨, 허용 횟수, 고칠 방법) — humanize-korean 분류표(A·F 번역투) 중 생기부에 맞는 것만.
TRANSLATIONESE: tuple[tuple[str, str, int, str], ...] = (
    (r"에\s?대(?:해서?|하여|한)", "~에 대해", 1, "'~에 대해 조사함' → '~을 조사함'처럼 조사로 바로 잇기"),
    (r"(?<!이)(?:을|를)\s?통(?:해서?|하여)", "~를 통해", 1, "'~로', '~하며', '~해서'로 바꾸거나 행동을 바로 쓰기"),
    (r"에\s?있어(?:서)?(?=[\s,])", "~에 있어", 0, "'~에서', '~할 때'로 바꾸기"),
    (r"되어(?:지[게는며고]|진|짐|졌)|하여지(?:게|는|며|고)", "이중 피동(~되어짐)", 0, "'~됨' 하나만 쓰거나 능동으로 바꾸기"),
    (r"에\s?의(?:해서?|하여|한)", "~에 의해", 0, "행위자를 앞세운 능동 서술로 바꾸기"),
    (r"(?:와|과)\s?관련(?:하여|해서?|된)", "~와 관련하여", 1, "'~에', '~의'로 줄이기"),
    (r"(?:을|를)\s?가지고\s?있", "~을 가지고 있음", 0, "'~이 있음', '~함'처럼 동사로 바로 쓰기"),
    (r"\d+\s?(?:개|가지)의|(?:두|세|네|다섯)\s?가지의?", "'N개의 ~' 나열", 1, "개수 틀을 되풀이하지 말고 내용을 바로 쓰기"),
    (r"[함됨짐]으로써", "~함으로써", 1, "'~해서', '~하며'로 바꾸거나 두 문장으로 나누기"),
)


def _translationese_findings(text: str) -> list[dict]:
    out = []
    for pattern, label, allowed, hint in TRANSLATIONESE:
        hits = [m.group().strip() for m in re.finditer(pattern, text)]
        if len(hits) > allowed:
            out.append(
                _finding(
                    "translationese",
                    f"번역투·피동 「{label}」",
                    f"「{label}」 {len(hits)}회",
                    hint,
                    len(hits),
                    min(len(hits) - allowed, 3),
                    hits[:3],
                )
            )
    return out


def _dash_findings(text: str) -> list[dict]:
    n = text.count(chr(0x2014)) + text.count(chr(0x2013))
    if n == 0:
        return []
    return [
        _finding(
            "dash",
            "줄표(—) 사용",
            f"줄표 {n}개",
            "생기부 서술형은 특수문자 지양 — 쉼표나 문장 나누기로 바꾸기",
            n,
            min(2 * n, 6),
            [],
        )
    ]


def ai_tell_report(
    text: str,
    category: str | None = None,
    *,
    source: str | None = None,
    sources: dict[str, str] | None = None,
    major: str | None = None,
) -> dict:
    """AI 문체 흔적 점검 결과.

    선택 인자(주지 않으면 예전과 같은 점검만 한다):
      category: 항목('자율·자치활동'·'동아리활동'·'진로활동' 또는 key) → 항목별 상투어 점검
      source: 입력 자료 원문 → 진로 맺음 근거 판단, 문체 예시 베낌에서 입력에 있는 어구 제외
      sources: {입력칸 라벨: 본문} → 입력 문장을 그대로 옮긴 곳 점검
      major: 희망 진로/학과 → 진로 맺음 핵심어에 더한다(source에는 넣지 않는다)

    반환: {
      "score": 0-100 (높을수록 퇴고 권장 지점이 많음, 판정 아님),
      "level": "낮음"|"보통"|"높음",
      "findings": [{kind, title, detail, hint, count, weight, examples}],
      "hints": ["같은 어미 4회 반복: 「~보임」 ... → 고칠 방법", ...],
      "stats": {"sentences", "chars", "mean_len", "length_cv"},
      "notice": 교사 최종 확인 안내 문구,
    }
    """
    text = text or ""
    sents = _sentences(text)
    findings = (
        _stock_findings(text)
        + _ending_findings(sents)
        + _length_findings(sents)
        + _opening_findings(sents)
        + _clause_shape_findings(sents)
        + _list_style_findings(sents)
        + _link_repeat_findings(text)
        + _ngram_findings(text)
        + _repeated_np_findings(text, source)
        + _closing_findings(sents)
        + _capstone_findings(sents)
        + _career_tail_findings(sents, source, major)
        + _example_copy_findings(text, source)
        + _dash_findings(text)
        + _translationese_findings(text)
        + _category_stock_findings(text, category)
        + _source_copy_findings(text, sources)
    )
    score = min(100, sum(f["weight"] for f in findings) * 2)
    level = "높음" if score >= 50 else "보통" if score >= 20 else "낮음"
    lengths = [len(s) for s in sents]
    mean = statistics.mean(lengths) if lengths else 0.0
    cv = (statistics.pstdev(lengths) / mean) if len(lengths) >= 2 and mean else 0.0
    return {
        "score": score,
        "level": level,
        "findings": findings,
        "hints": [f"{f['detail']} → {f['hint']}" for f in findings],
        "stats": {
            "sentences": len(sents),
            "chars": len(text),
            "mean_len": round(mean, 1),
            "length_cv": round(cv, 2),
        },
        "notice": AI_FINAL_CHECK_NOTICE,
    }


AI_FINAL_CHECK_NOTICE = (
    "AI 초안은 그대로 입력할 수 없습니다(2026 기재요령 p.19). 학생의 실제 수행과 다른 허위·과장이 "
    "없는지, 기재요령 유의사항을 지켰는지 교사가 직접 확인하고 고쳐 써 주세요. "
    "이 점검은 퇴고 도우미이며 AI 판별 결과가 아닙니다."
)


# 생성 프롬프트에 넣는 자연스러운 문체 규칙 (core/gemini의 새 생성기들이 공유)
_STOCK_LABELS = "', '".join(
    label for _p, label, _a in STOCK_PHRASES if "/" not in label and "'" not in label
)
NATURAL_STYLE_RULES = f"""[자연스러운 문체 원칙]
1. 문장 길이와 구조를 섞는다. 짧은 관찰 문장과 과정을 풀어 쓴 긴 문장을 함께 쓰고, 모든 문장을 같은 틀로 나열하지 않는다.
2. 구체적인 대상·행동·결과는 제공된 입력 자료에 있는 것만 쓴다. 자료에 없는 수치·장면·산출물을 만들지 않는다.
3. 다음 상투 표현은 쓰지 않거나 한 번 이하로만 쓴다: '{_STOCK_LABELS}'.
4. 같은 종결 어미('~함', '~보임', '~성장함' 등)를 연달아 쓰지 않는다. 입력 자료의 동사를 그대로 쓴다(조사함·만듦·물음·고침 등).
5. '첫째·둘째', '또한·더불어·나아가'로 이어 붙이는 나열 틀을 쓰지 않는다.
6. 마지막 문장을 '앞으로가 기대됨', '발전 가능성이 큼' 같은 덕담·요약으로 끝내지 않는다. 관찰된 변화나 구체적 장면으로 맺는다.
7. 추상적 칭찬보다 교사가 직접 본 구체적 순간(무엇을 하다가, 어떻게 바꿨는지)을 중심에 둔다.
8. 줄표(—), 글머리표, 번호, 굵은 글씨 등 서식 기호를 쓰지 않는다.
9. 번역투('~에 대해', '~를 통해', '~에 있어', '~에 의해', '~을 가지고 있음')와 이중 피동('~되어짐')을 쓰지 않는다."""


# 모든 생성·재작성·분량 조절 프롬프트에 넣는 공용 '사람이 쓴 듯한 문장' 블록.
# humanize-korean 분류표(번역투·피동·접속어 남발·기계적 병렬·관용구·리듬 균일성) 중
# 개조식 생기부 문체에 맞는 것만 추렸다. 판별기 회피용이 아니라 퇴고 품질 지침이다.
HUMANIZE_RULES = f"""[사람이 쓴 듯한 문장 원칙]
※ 아래 원칙이 사실 추가 금지, 개조식 명사형 종결, 글자·바이트 한도, 기재 금지 규칙과 부딪치면 언제나 뒤의 규칙을 따른다.
1. 문장 길이는 내용에 따라 달라지게. 사실 하나만 담으면 짧게, 과정이 이어지면 길게. 정해진 개수·자리를 채우려고 문장을 만들지 않는다. 모든 문장을 '~하며 ~함' 같은 한 틀이나 '~시간에', '~활동에서' 같은 장면 틀로 열지 않는다.
2. 종결 어미는 입력 자료의 동사를 그대로 쓴다(조사함·만듦·물음·고침 등). 특정 낱말로 바꿔 돌려 막지 않는다. 같은 어미를 세 문장 넘게 잇지 않는다.
3. 입력 자료에 있는 구체적 장면·동작·대상·수치를 앞세운다. 자료에 없는 내용은 만들지 않는다.
4. '역량', '함양', '다양한', '적극적으로', '깊이 있는', '주도적으로' 같은 추상어·평가어는 꼭 필요한 곳에만 한 번 이하로 쓴다. 다음 상투 표현도 쓰지 않거나 한 번 이하로만 쓴다: '{_STOCK_LABELS}'.
5. 번역투를 풀어 쓴다: '~에 대해 조사함'→'~을 조사함', '~에 있어'→'~에서', '~을 가지고 있음'→'~이 있음', '~와 관련하여'→'~에'.
6. 피동·이중 피동('~되어짐', '~에 의해 ~됨')을 줄이고 행동이 앞에 오는 능동 서술로 쓴다.
7. '이를 통해', '이러한 경험을 바탕으로', '또한', '더불어', '나아가'로 문장을 잇지 않는다. 앞뒤 내용이 흐름을 만들게 한다.
8. 관찰한 사실은 단정해 쓴다. '~할 수 있음', '~로 판단됨' 같은 완곡을 겹쳐 쓰지 않는다.
9. 첫 문장을 '~에 관심이 많아', '~에 대한 열정을 바탕으로' 같은 정형구로 열지 않는다. 구체적 활동이나 장면으로 시작한다.
10. 마지막 문장은 입력 자료의 마지막 사실이나 가장 구체적인 장면으로 끝낸다. 앞 문장들을 묶어 평가·요약하는 문장(~을 통해 ~하는 역량이 드러남, ~원리를 바르게 이해함)을 덧붙이지 않는다. 덕담도 쓰지 않는다.
11. '두 가지', 'N개의 ~' 같은 개수 틀과 '~적 ~'(체계적 접근, 전략적 사고) 같은 한자어 명사 나열을 되풀이하지 않는다.
12. 줄표(—), 글머리표, 번호, 따옴표 강조, 마크다운 서식을 쓰지 않는다. 학생 이름·인칭 대명사를 쓰지 않는다.
13. 평가 부사(구체적으로, 명확히, 바르게, 정확히, 꼼꼼히, 끝까지, 스스로, 다각도로, 면밀히, 철저히)와 정도 수식어(미세한, 세밀한, 정밀한, 정량적, 심층적)는 입력 자료에 같은 말이 있을 때만 쓴다. 입력에 없는 세부 동작(데이터를 기록함, 그래프로 시각화함 등)을 만들지 않는다.
14. 덕목에 이름을 붙여 '보임'으로 맺지 않는다(유연함·꼼꼼함·책임감·성실함을 보임). 그 덕목이 드러난 행동만 적고, 근거 행동이 자료에 없으면 그 낱말을 지운다. 지운 자리를 새 사실로 채우지 않는다.
15. 한 사실은 한 번만 쓴다. 같은 관찰을 말만 바꿔 다시 서술하거나 뜻이 같은 동사 둘을 겹쳐 쓰지 않는다(분석하고 검토함). 같은 명사구는 한 문장과 이웃 문장에서 한 번만 쓰고, 입력 두 곳에 같은 말이 겹치면 하나로 합쳐 서술한다('오차 원인을 되짚어 보며 오차 원인을 분석함'→'오차 원인을 되짚어 분석함'). 쓸 사실이 떨어지면 목표 분량보다 짧아도 거기서 끝낸다. 활동은 일어난 순서대로 쓴다.
16. 입력 자료에 변화·성장 내용이 없으면 '처음에는', '점차', '~하면서 ~로 바뀜', '한층 성장함' 같은 변화 서술을 쓰지 않는다. 변화는 자료에 적힌 것만 쓴다.
17. 입력 문장을 6어절 넘게 그대로 옮기지 않는다. 행동·대상만 남기고 교사의 관찰 문장으로 새로 쓴다.
18. 앞 문장에 쓴 내용을 '이를 바탕으로'로 받아 되풀이하지 않는다. 이웃 문장에 같은 명사를 같은 조사로 거듭 쓰지 않는다('당량점을 찾아냄. … 당량점을 결정함'→한 문장으로)."""


# 초안 생성 프롬프트용 'AI 티 피하기' 요약 블록. 번역투 허용 횟수는 TRANSLATIONESE(점검 기준)에서
# 그대로 가져와 생성 단계 예방과 사후 점검이 같은 기준을 쓰게 한다. 짧게 유지(토큰 비용).
_TRANSLATIONESE_LIMITS = ", ".join(
    f"'{label}' " + ("쓰지 않음" if allowed == 0 else f"{allowed}회 이하")
    for _p, label, allowed, _h in TRANSLATIONESE
    if label.startswith("~")
)
AI_TELL_AVOID_RULES = f"""[AI 티 피하기 — 'AI 티 점검'과 같은 기준. 사실·개조식 종결·한도·기재 금지 규칙이 언제나 우선]
1. 번역투는 글 전체에서 이 횟수를 넘기지 않는다: {_TRANSLATIONESE_LIMITS}.
2. 같은 꼴 낱말 셋을 쉼표로 늘어놓는 삼단 나열과 모든 문장을 같은 뼈대로 찍어 내는 기계적 병렬을 쓰지 않는다.
3. '또한', '더불어', '나아가', '이를 통해' 같은 접속어로 문장을 열지 않는다.
4. 문장 길이와 어미를 고르게 맞추지 않는다. 짧은 문장과 긴 문장을 섞는다.
5. '성장함', '역량을 기름', '자세를 갖춤' 같은 상투적 맺음을 되풀이하지 않는다.
6. 한 낱말 앞에 꾸밈말을 둘 넘게 겹치지 않는다(과한 수식 금지)."""
