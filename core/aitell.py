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
    (r"구체적(?:으로)", "구체적으로", 1),
)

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


# 묶어서 셀 상투적 복합 어미 (그 밖에는 마지막 한 글자: '정리함'·'답함' → '함')
_COMPOUND_ENDINGS = ("드러남", "성장함", "돋보임", "보임", "기름", "키움", "보여줌")


def _ending(sentence: str) -> str:
    """문장의 종결 어미 키(예: '보임', '드러남', '함', '임')."""
    words = _WORD_RE.findall(sentence)
    if not words:
        return ""
    last = words[-1]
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
            "일부 문장은 '~드러남', '~이끎', '~정리함'처럼 내용에 맞는 다른 동사로 맺거나 두 문장을 하나로 합치기",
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
    if cv >= 0.2:
        return []
    return [
        _finding(
            "uniform_length",
            "문장 길이가 고름",
            f"{len(sents)}문장 평균 {mean:.0f}자, 변동계수 {cv:.2f} (0.2 미만)",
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


def ai_tell_report(text: str) -> dict:
    """AI 문체 흔적 점검 결과.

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
        + _ngram_findings(text)
        + _closing_findings(sents)
        + _dash_findings(text)
        + _translationese_findings(text)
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
4. 같은 종결 어미('~함', '~보임', '~성장함' 등)를 연달아 쓰지 않는다. 내용에 맞는 동사로 맺는다(예: ~정리함, ~이끎, ~바꿈, ~드러남).
5. '첫째·둘째', '또한·더불어·나아가'로 이어 붙이는 나열 틀을 쓰지 않는다.
6. 마지막 문장을 '앞으로가 기대됨', '발전 가능성이 큼' 같은 덕담·요약으로 끝내지 않는다. 관찰된 변화나 구체적 장면으로 맺는다.
7. 추상적 칭찬보다 교사가 직접 본 구체적 순간(무엇을 하다가, 어떻게 바꿨는지)을 중심에 둔다.
8. 줄표(—), 글머리표, 번호, 굵은 글씨 등 서식 기호를 쓰지 않는다.
9. 번역투('~에 대해', '~를 통해', '~에 있어', '~에 의해', '~을 가지고 있음')와 이중 피동('~되어짐')을 쓰지 않는다."""


# 모든 생성·재작성·분량 조절 프롬프트에 넣는 공용 '사람이 쓴 듯한 문장' 블록.
# humanize-korean 분류표(번역투·피동·접속어 남발·기계적 병렬·관용구·리듬 균일성) 중
# 개조식 생기부 문체에 맞는 것만 추렸다. 판별기 회피용이 아니라 퇴고 품질 지침이다.
HUMANIZE_RULES = """[사람이 쓴 듯한 문장 원칙]
※ 아래 원칙이 사실 추가 금지, 개조식 명사형 종결, 글자·바이트 한도, 기재 금지 규칙과 부딪치면 언제나 뒤의 규칙을 따른다.
1. 문장 길이에 강약을 둔다. 짧은 관찰 문장과 과정을 이어 쓴 긴 문장을 섞고, 같은 길이·같은 틀의 문장을 나란히 늘어놓지 않는다.
2. 종결 어미는 내용에 맞는 동사로 고른다(~정리함, ~이끎, ~바꿈, ~드러남, ~기록함, ~한 점이 눈에 띔 등). 같은 어미를 세 문장 넘게 잇지 않는다.
3. 입력 자료에 있는 구체적 장면·동작·대상·수치를 앞세운다. 자료에 없는 내용은 만들지 않는다.
4. '역량', '함양', '다양한', '적극적으로', '깊이 있는', '주도적으로' 같은 추상어·평가어는 꼭 필요한 곳에만 한 번 이하로 쓴다.
5. 번역투를 풀어 쓴다: '~에 대해 조사함'→'~을 조사함', '~에 있어'→'~에서', '~을 가지고 있음'→'~이 있음', '~와 관련하여'→'~에'.
6. 피동·이중 피동('~되어짐', '~에 의해 ~됨')을 줄이고 행동이 앞에 오는 능동 서술로 쓴다.
7. '이를 통해', '이러한 경험을 바탕으로', '또한', '더불어', '나아가'로 문장을 잇지 않는다. 앞뒤 내용이 흐름을 만들게 한다.
8. 관찰한 사실은 단정해 쓴다. '~할 수 있음', '~로 판단됨' 같은 완곡을 겹쳐 쓰지 않는다.
9. 첫 문장을 '~에 관심이 많아', '~에 대한 열정을 바탕으로' 같은 정형구로 열지 않는다. 구체적 활동이나 장면으로 시작한다.
10. 마지막 문장을 '앞으로가 기대됨', '성장 가능성이 큼' 같은 덕담·요약으로 맺지 않는다.
11. '두 가지', 'N개의 ~' 같은 개수 틀과 '~적 ~'(체계적 접근, 전략적 사고) 같은 한자어 명사 나열을 되풀이하지 않는다.
12. 줄표(—), 글머리표, 번호, 따옴표 강조, 마크다운 서식을 쓰지 않는다. 학생 이름·인칭 대명사를 쓰지 않는다."""
