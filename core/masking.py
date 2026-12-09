# -*- coding: utf-8 -*-
"""개인정보 마스킹 (Gemini API 전송 전 치환, 결과에서 복원)."""

import re
import unicodedata
from collections import Counter

# 마스킹 자동 제안에 쓰는 대표 성씨 (~40자)
# 드문 성씨는 일반어 오탐이 적은 것(탁·봉)만 넣는다 — 봉사자 등은 불용어로 막는다.
_SURNAMES = "김이박최정강조윤장임한오서신권황안송류전홍고문양손배백허유남심노하곽성차주우구민탁봉"

# 성씨로 시작하지만 이름이 아닐 가능성이 높은 흔한 단어 (오탐 제외용)
_NAME_STOPWORDS = {
    "김치", "이해", "이상", "이후", "이내", "이번", "박수", "정도", "정리",
    "조사", "주제", "안내", "문제", "문장", "성적", "성장", "신청", "권장",
    "장점", "고민", "최고", "최선",
    "전체", "전원", "전반", "최종", "최대", "최소", "안전", "조원", "주변",
    "작성", "성실", "성취", "구성", "구분", "고려", "남은", "심화",
    # 2글자 일반 명사 (문맥 패턴 오탐 방지)
    "신호", "오차", "정보", "이론", "이유", "이용", "이동", "이전", "이하", "이미",
    "정확", "정책", "정답", "정의", "조건", "조직", "조절", "주요", "주장", "주의",
    "전공", "전략", "전문", "전시", "전달", "전환", "장면", "장치", "강조", "강의",
    "고등", "고전", "구조", "구체", "구현", "한계", "한국", "안정", "유사", "유용",
    "유지", "유형", "서술", "서론", "성격", "성과", "신뢰", "심리", "양식", "양성",
    "오류", "오염", "우수", "우주", "문학", "문화", "민주", "배경", "백과", "차이",
    "차원", "노력", "남북", "허용", "황금", "임무", "임상", "윤리",
    # 3글자 일반 명사
    "이야기", "문제점", "장단점", "정확성", "신뢰성", "주인공", "전문가", "전문성",
    "정체성", "안정성", "안전성", "유사성", "유용성", "우수성", "이해도", "성취도",
    "성취감", "성장기", "한국어", "한국사", "한계점", "차이점", "차별화", "구성원",
    "구조물", "오염원", "오염도", "오차율", "강수량", "강의실", "고령화", "서비스",
    "서술형", "노동자", "노인층", "민주주", "박물관", "백과사", "배경지", "심리학",
    "신재생", "양성자", "우주선", "유전자", "유기체", "정보화", "주제어", "전시회",
    "전자기", "조원들", "이산화", "고등학", "정치학", "경제학", "문학적", "임계점",
    "최적화", "최댓값", "최솟값", "장기간", "단기간", "주기율", "구심력", "원심력",
    "전동기", "발전기", "전기장", "자기장", "안내문", "신문사", "문제집", "조사지",
    "정의감", "책임감", "성실성", "주체성", "협동심", "호기심", "고정관", "고유명",
    # 드문 성씨(탁·봉)로 시작하는 일반어
    "탁구", "탁자", "탁월", "탁구공", "탁구부", "탁월성", "탁상공",
    "봉사", "봉투", "봉사자", "봉사단", "봉사부", "봉사회", "봉우리", "봉사상", "봉합술",
}

# 성씨 글자로 시작하는 생기부·교과(과학·인문·사회)·학교생활 일반 명사 (오탐 제외 확장 목록).
# 흔한 이름(하늘·유리·한결·은별·장미 등)과 겹치는 낱말은 일부러 넣지 않는다 — 이름표·'학생' 문맥 탐지 보존.
_COMMON_NOUNS = frozenset(
    """
    김장 김밥 김치찌개
    이념 이론적 이산 이온 이익 이외 이웃 이주 이중 이차 이탈 이행 이점 이해력 이해관계 이용자 이동량
    이산화탄소 이상적 이상기후 이온화 이항 이후로 이진법 이진수 이민 이변 이성 이월 이윤
    박막 박물 박사 박자 박탈 박테리아 박람회 박해 박동 박차
    최적 최초 최근 최신 최상 최하 최저 최고점 최적화 최종적 최댓 최솟 최다 최장 최단 최후 최소화 최대화
    정밀 정량 정성 정수 정치 정부 정상 정서 정신 정의적 정적 정전 정점 정제 정착 정체 정해
    정확도 정규 정규화 정렬 정류 정류장 정리본 정보량 정보원 정비 정사각 정삼각 정육면 정족수 정당
    정치적 정책적 정보화 정서적 정신적 정지 정상성 정반대 정답률 정교 정독 정돈 정면 정사 정약용
    강수 강화 강도 강물 강변 강우 강연 강사 강점 강제 강조점 강약 강산 강철 강대국 강수량 강수일
    조사 조절 조건 조직 조합 조류 조화 조력 조명 조언 조정 조치 조형 조례 조약 조세 조상 조선 조성
    조수 조업 조립 조사관 조사표 조작 조작변인 조회 조기 조별 조장 조원 조사지 조선시대 조형물
    윤리적 윤곽 윤활 윤작 윤년 윤리학
    장애 장기 장소 장비 장벽 장르 장식 장치 장마 장면 장시간 장단 장관 장학 장학금 장려 장래 장애물
    장거리 장편 장인 장내 장점 장기적
    임상 임계 임무 임의 임대 임금 임시 임원 임신 임기 임야 임업
    한계 한글 한국 한자 한문 한복 한옥 한식 한류 한파 한정 한도 한편 한층 한해 한낮 한동안 한쪽
    한계점 한국어 한국사 한국인 한반도 한계치 한정적
    오염 오차 오류 오답 오존 오수 오후 오전 오해 오용 오락 오목 오목렌즈 오감 오각형 오솔 오산화
    오염물 오염원 오염도 오염수 오차율 오차범위 오리엔 오케스트라
    서식 서술 서론 서명 서류 서적 서점 서식지 서비스 서양 서열 서울 서신 서약 서평 서사 서체
    서식처 서술어 서술형 서사시 서양사 서명운동 서평문
    신호 신체 신입 신뢰 신청 신문 신경 신고 신규 신속 신장 신생 신용 신념 신분 신화 신약 신소재
    신재생 신진대사 신경계 신경망 신호등 신체적 신뢰도 신문고 신입생 신기술 신선 신비감 신설 신앙
    권리 권한 권력 권위 권역 권고 권유 권장 권선 권리장전
    황사 황금 황산 황토 황색 황화 황도 황제 황무지 황산화 황소
    안전 안정 안내 안건 안경 안구 안목 안부 안심 안락 안정성 안전성 안정화 안전망 안내문 안건지
    송신 송전 송유 송출 송금 송별 송전선 송신기 송수신
    류수
    전기 전략 전환 전자 전류 전압 전력 전파 전달 전도 전송 전염 전쟁 전통 전개 전국 전망 전반적
    전산 전용 전제 전체적 전후 전시 전공 전문 전염병 전기차 전도도 전해질 전기장 전자기 전력량 전자파
    전구 전극 전류계 전압계 전기분해 전사 전시물 전시회 전단 전단지 전입 전출 전학 전학생 전과정
    홍보 홍수 홍역 홍조 홍보물 홍보문
    고체 고온 고압 고도 고립 고정 고유 고속 고객 고장 고대 고향 고층 고령 고령화 고분자 고찰 고안
    고유어 고정관념 고체화 고배율 고생대 고려 고려시대 고문 고전 고전적 고난도 고득점 고학년 고학력
    문제 문화 문학 문항 문법 문단 문장 문서 문헌 문자 문명 문맥 문화재 문제점 문제집 문해력 문학적
    문화적 문명사 문답 문구 문의 문집 문체 문예 문인 문호
    양분 양성 양식 양자 양상 양극 양면 양방향 양적 양질 양육 양서류 양이온 양력 양봉 양파 양식장
    손실 손상 손해 손익 손가락 손목 손글씨
    배출 배양 배열 배치 배경 배려 배분 배아 배설 배수 배합 배터리 배출량 배양액 배양기 배기가스
    배경지식 배율 배송 배역 배우 배심원 배심제
    백색 백신 백분율 백과 백과사전 백업 백혈구 백악기 백색광 백열등 백색소음 백두대간
    허가 허용 허위 허점 허브 허상 허구 허파
    유전 유기 유도 유체 유입 유출 유형 유사 유지 유용 유발 유물 유적 유산 유학 유행 유동 유리병
    유전자 유전체 유기체 유기물 유기농 유전학 유전형 유도체 유속 유량 유역 유추 유의미 유의점 유효
    유한 유익 유인 유입량 유통 유권자 유교 유비쿼터스
    남극 남반구 남부 남용 남녀 남북 남쪽 남성 남획 남향 남해
    심화 심리 심장 심폐 심층 심사 심각 심미 심해 심박수 심의 심층적 심폐소생술 심상 심신
    노력 노동 노화 노출 노인 노선 노트 노래 노폐물 노동자 노동력 노년 노후 노폐 노벨상
    하천 하류 하수 하강 하락 하천수 하수도 하수처리 하층 하위 하부 하단 하계 하루 하교 하교길
    하중 하한 하향 하천변 하구 하역 하청 하이브리드
    곽란
    성장 성분 성질 성향 성능 성별 성과 성인 성격 성공 성찰 성숙 성층권 성장률 성취 성실 성적
    성장기 성분비 성리학 성호사설 성대 성형 성실성 성취도 성취감 성과물
    차이 차원 차량 차별 차단 차이점 차례 차트 차시 차등 차선 차용 차폐
    주제 주장 주기 주목 주체 주요 주민 주변 주파수 주파 주식 주택 주입 주된 주도 주거 주권 주석
    주의력 주의점 주제어 주제문 주기율 주기율표 주인공 주행 주말 주간 주최 주관 주어 주차 주차장
    우주 우수 우선 우려 우울 우세 우위 우량 우산 우편 우측 우천 우주선 우울증 우열 우회
    구조 구성 구분 구체 구현 구역 구간 구매 구입 구상 구술 구심 구심력 구조물 구조적 구성원 구성비
    구름 구멍 구토 구호 구급 구급차 구청 구도 구문 구어 구독 구비 구전
    민주 민원 민족 민간 민속 민법 민감 민감도 민주주의 민주적 민요 민화
    탁도 탁본
    우리 이런 이러한 이같은 이들 이와 이에 이를
    봉건 봉건제 봉쇄 봉지
    """.split()
)
_NAME_STOPWORDS.update(_COMMON_NOUNS)

# 3글자 이름 후보의 끝 글자 판정 (조사·어미가 붙은 일반어 '오차를·조사해·신호의' 배제).
# _HARD_END: 이름 끝 글자로 거의 쓰이지 않는 조사·어미 → 문맥 근거(이름표·학생 등) 없으면 거부.
# _SOFT_END: 이름에도 흔한 글자(지은·하은·민지·태한) → 조사가 붙은 형태('김지은은')로도
#            등장했거나 문맥 근거가 있을 때만 인정.
_HARD_END = frozenset("을를이가의와과에해했며고게던된됨함음적들히")
_SOFT_END = frozenset("은는도만서로한하지")

# 이름 뒤에 붙을 수 있는 조사 (오탐 판별용 — 떼어낸 형태가 흔한 명사면 이름이 아니다)
_JOSA_TAIL = ("은", "는", "이", "가", "을", "를", "의", "와", "과", "도", "만", "에", "서", "로")


def _looks_like_common_word(token: str) -> bool:
    """'전체가', '정리를'처럼 조사가 붙은 일반 명사인지 판정한다."""
    if token in _NAME_STOPWORDS:
        return True
    if len(token) >= 3 and token[-1] in _JOSA_TAIL and token[:-1] in _NAME_STOPWORDS:
        return True
    return False

# 성씨 + 1~2글자, 한글 경계로 둘러싸인 독립 단어
_NAME_PATTERN = re.compile(rf"(?<![가-힣])[{_SURNAMES}][가-힣]{{1,2}}(?![가-힣])")
# 성씨 + 1~2글자 뒤에 (공백 있을 수도 있음) "학생"이 바로 이어지는 경우
_NAME_STUDENT_PATTERN = re.compile(rf"(?<![가-힣])([{_SURNAMES}][가-힣]{{1,2}})(?=\s*학생(?!회|들))")
# 성씨 + 1~2글자 뒤에 (공백 있을 수도 있음) "학생/군/양"이 이어지는 경우 (자동 탐지용)
# - "학생"은 2~3글자 모두 허용('학생회·학생들' 제외).
# - "군/양"은 '정보 양이'처럼 일반어와 겹치므로 3글자 이름에만 허용.
_NAME_TITLE_PATTERN = re.compile(
    rf"(?<![가-힣])([{_SURNAMES}][가-힣]{{1,2}})(?=\s*학생(?!회|들))"
    rf"|(?<![가-힣])([{_SURNAMES}][가-힣]{{2}})(?=\s*(?:군|양)(?:은|는|이|가|을|를|의|과|와|도|만|에게)?(?![가-힣]))"
)
# 성씨 + 1~2글자 뒤에 조사가 바로 붙은 경우 (예: 김철수는, 김철수가) — 이름 부분만 포착.
# 한국어 산문에서 이름은 대부분 조사와 붙어 쓰이므로 자동 탐지에서는 이 형태도 센다.
_NAME_PARTICLE_PATTERN = re.compile(
    rf"(?<![가-힣])([{_SURNAMES}][가-힣]{{1,2}})"
    r"(?=(?:은|는|이|가|을|를|의|와|과|도|만|께서|께|에게서|에게는|에게도|에게|한테서|한테|이랑|랑|"
    r"처럼|보다|이나|나)(?![가-힣]))"
)
# '홍길동이는·홍길동이가'처럼 이름 뒤에 '이'를 붙여 부르는 꼴(조사가 이어질 때만) — 이름(3자) 부분만.
_NAME_I_SUFFIX_PATTERN = re.compile(
    rf"(?<![가-힣])([{_SURNAMES}][가-힣]{{2}})이"
    r"(?=(?:는|가|를|의|도|와|랑|만|에게|한테|처럼)(?![가-힣]))"
)
# 이름표 낱말: '이름'·'성명'·'학생명'·'제출자'·'작성자'(앞에 '학생'이 붙어도 됨). 낱말 앞은 한글이 아니고
# 뒤에는 콜론 또는 공백이 있어야 한다('성명서를'·'이름이' 같은 낱말 속 일치 방지).
_LABEL_WORDS = r"(?<![가-힣])(?:학생\s*)?(?:이름|성명|학생명|제출자|작성자)"
# "이름: 이영희", "제출자 이영희"처럼 이름임이 분명한 문맥 (1회만 나와도 인정)
_NAME_LABEL_PATTERN = re.compile(
    rf"{_LABEL_WORDS}(?:\s*[:：]\s*|\s+)([{_SURNAMES}][가-힣]{{1,2}})(?![가-힣])"
)

# ── 닫힌 성씨 목록 밖의 이름(채수아·표지민·남궁민수) — 명시적 이름표·'학생' 문맥에서만 ──
# 드문 성씨까지 넣은 확장 목록(이름표 콜론 없음·'OOO 학생' 문맥 전용)과 두 글자 성씨.
_EXT_SURNAMES = _SURNAMES + (
    "채표염변편견경계공국기길나단도동두라마맹명모목묵반방복빈사상석선설소승시아어엄여연엽예옥온왕요용운원"
    "위육은음인자제좌지진천초추태판팽평포풍피필하학함해현형호화환후흥갈감옹"
)
_COMPOUND_SURNAMES = ("남궁", "제갈", "선우", "독고", "황보", "사공", "서문", "동방")
_COMPOUND_RE = "|".join(_COMPOUND_SURNAMES)
# 이름표 + 아무 한글 2~4자. 콜론('이름: ')이 있으면 성씨 제한 없이, 없으면 확장 성씨·3자(복성 4자)만.
_NAME_LABEL_OPEN_PATTERN = re.compile(
    rf"{_LABEL_WORDS}(?:\s*([:：])\s*|\s+)([가-힣]{{2,4}})(?![가-힣])"
)
# 'OOO 학생' 문맥 전용 — 거의 모든 한 글자 성씨(희성 곡·뇌·빙·즙 등 포함). 문맥이 강한 대신 첫 글자
# 제한이 느슨하므로, 3자 고정 + 끝 글자·가운데 글자 규칙(_open_title_name_ok)으로 일반어를 거른다.
_BROAD_SURNAMES = _EXT_SURNAMES + (
    "가간개곡관교군궁근금난낭내뇌누담당대독돈등란랑려로뢰리림만매묘미범부비빙삼섭손수순십애야영점"
    "종준즙증창춘탄"
)
# 'OOO 학생' — 성씨(넓은 목록) + 2자 또는 복성 + 2자 ('학생회·학생들' 제외)
_NAME_TITLE_OPEN_PATTERN = re.compile(
    rf"(?<![가-힣])((?:{_COMPOUND_RE})[가-힣]{{2}}|[{_BROAD_SURNAMES}][가-힣]{{2}})(?=\s*학생(?!회|들))"
)
# 확장 성씨로 시작하는 교과 용어(이름표·'학생' 문맥에서도 이름이 아님)
_TERM_STOPWORDS = frozenset(
    {
        "표현형", "유전형", "표준화", "표본", "표면적", "표지판", "염색체", "염기서", "염분도", "변화량",
        "변화율", "변이체", "변환식", "편미분", "편차값", "반응물", "반응식", "생성물", "방정식", "방향성",
        "도함수", "도형들", "동위체", "동역학", "운동량", "원자량", "원소들", "위치량", "열량계",
        "용해도", "용질량", "질량비", "석회암", "소화액", "연소열", "연속체", "공명체", "공식들",
    }
)
# 3자 교과 용어 끝 글자(이름 끝으로는 거의 안 쓰임) — 확장 성씨 문맥에서만 쓴다.
_TERM_END = frozenset("량률율체력법론질값액핵막층류물계식")
# 반복만으로 잡는 3글자 후보의 교과 용어 끝 글자('변화량·성장률·하천수질') — 이름 끝으로도 흔한
# '식(민식)·율(서율)'은 뺀다.
_REPEAT_TERM_END = _TERM_END - {"식", "율"}
# '성실한·이끄는 학생' 같은 관형형 끝 글자 — 확장 성씨 '학생' 문맥에서 거부(이름 끝으로 드문 글자만).
# '은·인·운'은 이름 끝에도 흔해(하은·서인·지운) 여기 두지 않고 가운데 글자로 따로 가린다.
_ADNOMINAL_END = frozenset("한는던된할적별일른런쁜픈")
# 끝 글자별로 '형용사·서술격 관형형'을 만드는 가운데 글자.
#   운: ㅂ 불규칙(어려운·가벼운·고마운·새로운·무서운·귀여운·놀라운·가까운)
#   인: 서술격(-적인·-국인·-중인)   은: 수줍은·상받은·젊은 류   준: 도와준·알려준
_AMBIG_END_MID = {
    "운": frozenset("가거까꺼러려로마벼서여워라다"),
    "인": frozenset("적국중"),
    "은": frozenset("받같줍곧얕늙젊넓깊높좋많작낮없있"),
    "준": frozenset("와워려쳐여"),
}
# '학생' 앞에 자주 오는 집단·신분 낱말 끝 글자(우리반·방송부·응원단·졸업생·고학년)
_GROUP_END = frozenset("반부팀단생년")
# 넓은 성씨로 시작하는 '학생' 앞 일반 낱말(이름 끝 글자와 겹쳐 규칙만으로는 못 거르는 것)
_TITLE_STOPWORDS = frozenset(
    {
        "동아리", "기숙사", "방과후", "장애인", "외국인", "한국인", "미국인", "지식인", "현대인", "사회인",
        "후배인", "선배인", "친구인", "상당수", "대다수", "나머지", "부반장", "부회장", "원어민", "다문화",
        "전학온", "신입", "전학", "이런", "그런", "남다른", "배운", "도운", "고운",
    }
)


# '학생 박서연은', 'OOO 학생 박서연은'처럼 '학생' 뒤에 오는 3자 이름(닫힌 성씨 목록만).
# 조사가 바로 붙은 형태만 본다('학생 이해를 돕기'·'학생 정보를'은 뒤에 조사가 없어 걸리지 않음).
# 거부 조건은 'OOO 학생' 목록 밖 후보와 같은 _open_title_name_ok(조사·어미·교과 용어·집단 낱말 끝)를 쓴다.
_NAME_AFTER_TITLE_PATTERN = re.compile(
    rf"학생\s+([{_SURNAMES}][가-힣]{{2}})"
    r"(?=(?:은|는|이|가|을|를|의|와|과|도|만|에게|께서)(?![가-힣]))"
)
# '학생' 뒤에 조사와 함께 자주 오는 3자 일반 낱말(성씨 글자로 시작) — 이름 후보에서 뺀다.
_AFTER_TITLE_STOPWORDS = frozenset(
    {
        "주도성", "정체성", "성취도", "성취감", "안정감", "이해도", "정확성", "유창성", "전문성",
        "성실성", "우수성", "유연성", "고유성", "구체성", "한계점", "문제점", "장단점", "공통점",
        "차이점", "주인공", "구성원", "민주성", "성장기",
    }
)


# ── 성 없이 부르는 두 글자 이름('지우 학생은 … 지우는 …') ──
# 'OO 학생' 앞 두 글자는 '모든·다른·해당·우리' 같은 일반어가 많아, 같은 글에서 그 두 글자가
# 조사와 함께(지우는·지우가·지우의) 따로 한 번 더 나올 때만 이름으로 본다('학생'만 — 군·양은 제외).
_GIVEN2_TITLE_PATTERN = re.compile(r"(?<![가-힣])([가-힣]{2})(?=\s*학생(?!회|들))")
_GIVEN2_STOP = frozenset(
    """
    우리 저희 일부 다수 소수 전체 모두 각자 여러 해당 모든 다른 같은 많은 어떤 대부 상위 하위 남자 여자
    일반 우수 모범 희망 참여 신청 담당 학급 동료 후배 선배 친구 또래 재학 졸업 전학 신입 외국 장애 특수
    본교 타교 중등 초등 고교 대학 소속 대상 지도 관련 개별 각반 그런 이런 저런 새로 처음 혼자 함께 모둠
    교과 과목 학년 반의 해의 기타 나머 대표 일반고 중학 고등 이과 문과 체육 미술 음악 과학 수학 영어
    """.split()
)
# 두 글자 이름 끝으로 드문 관형형·조사·집단 낱말 끝 글자('다른·모든·좋은'은 가운데 판정으로 따로 거른다)
_GIVEN2_BAD_END = frozenset("든른던한는된할떤런쁜픈적들의") | _GROUP_END
_GIVEN2_PARTICLES = r"(?:이는|이가|이를|이의|이도|이랑|는|가|를|의|도|랑|에게|한테|와|과)"
# 성과 이름 사이를 한 칸 띄운 꼴('홍 길동 학생', '이름: 김 민준') — 강한 문맥에서만.
_SPACED_NAME_TITLE_PATTERN = re.compile(
    rf"(?<![가-힣])([{_SURNAMES}]) ([가-힣]{{2}})"
    r"(?=\s*(?:학생(?!회|들)|(?:군|양)(?:은|는|이|가|을|를|의|과|와|도|만|에게)?(?![가-힣])))"
)
_SPACED_NAME_LABEL_PATTERN = re.compile(
    rf"{_LABEL_WORDS}\s*[:：]\s*([{_SURNAMES}]) ([가-힣]{{2}})(?![가-힣])"
)
# 별명: "별명은 '짱구'", "'꼬마박사'라는 별명" — 따옴표 안 2~12자.
_Q_OPEN = "'\"" + chr(0x2018) + chr(0x201C) + "「『"
_Q_CLOSE = "'\"" + chr(0x2019) + chr(0x201D) + "」』"
_NICK_BODY = rf"[{_Q_OPEN}]\s*([^{_Q_OPEN}{_Q_CLOSE}\n]{{2,12}}?)\s*[{_Q_CLOSE}]"
_NICKNAME_PATTERNS = (
    re.compile(r"별명\s*(?:은|이|인|으로|이라는|도)?\s*" + _NICK_BODY),
    re.compile(_NICK_BODY + r"\s*(?:\(이\)|이)?라(?:는|고\s*(?:불리는|불린|불렸|불림))\s*별명"),
)


def _given2_ok(w: str) -> bool:
    """성 없는 두 글자 이름 후보(지우·하은)가 일반어·관형형이 아닌지."""
    if len(w) != 2 or w in _GIVEN2_STOP or w in _TITLE_STOPWORDS or _looks_like_common_word(w):
        return False
    if w[1] in _GIVEN2_BAD_END:
        return False
    # '많은·좋은·어려운'류(가운데 판정을 두 글자에 맞춰 첫 글자로 본다)
    mids = _AMBIG_END_MID.get(w[1])
    return not (mids and w[0] in mids)


def _ambiguous_adnominal(w: str) -> bool:
    """'어려운·외국인·수줍은·도와준'처럼 이름 끝 글자(운·인·은·준)로 끝나는 관형형 낱말인지."""
    if len(w) != 3:
        return False
    mids = _AMBIG_END_MID.get(w[-1])
    return bool(mids) and w[1] in mids


def _open_name_blocked(w: str) -> bool:
    """닫힌 목록 밖 이름 후보의 공통 거부 조건(흔한 낱말·교과 용어·조사·어미 끝)."""
    if _looks_like_common_word(w) or w in _TERM_STOPWORDS:
        return True
    if len(w) >= 3 and w[:-1] in _TERM_STOPWORDS and w[-1] in _JOSA_TAIL:
        return True
    return len(w) >= 3 and w[-1] in _HARD_END


def _starts_with_surname(w: str, surnames: str = _EXT_SURNAMES) -> bool:
    if len(w) == 4:
        return w[:2] in _COMPOUND_SURNAMES
    return w[:1] in surnames


def _open_label_name_ok(w: str, colon: bool) -> bool:
    """이름표 뒤 이름 후보. 콜론이 있으면 2~4자 아무 한글, 없으면 확장 성씨 3자(복성 4자)만."""
    if _open_name_blocked(w):
        return False
    if colon:
        return True
    if len(w) not in (3, 4) or not _starts_with_surname(w):
        return False
    return w[-1] not in _TERM_END


def _open_title_name_ok(w: str, particle_seen: set[str]) -> bool:
    """'OOO 학생' 후보(넓은 성씨 3자·복성 4자).

    거부: 흔한 낱말·교과 용어(표현형·염색체·변화량), 교과 용어 끝(량·률·체…), 집단 낱말(우리반·방송부),
    관형형 끝('성실한·이끄는' — 조사 붙은 형태로도 나왔으면 허용), 이름 끝과 겹치는 관형형
    ('어려운·외국인·수줍은·도와준' — 가운데 글자로 판정). '채하은·표지운·변서인'은 통과한다.
    """
    if w in _TITLE_STOPWORDS or _open_name_blocked(w) or not _starts_with_surname(w, _BROAD_SURNAMES):
        return False
    if w[-1] in _TERM_END or w[-1] in _GROUP_END or _ambiguous_adnominal(w):
        return False
    return not (w[-1] in _ADNOMINAL_END and w not in particle_seen)
# "3학년 2반 이영희", "2반 15번 이영희"처럼 학반·번호 뒤에 오는 이름 (1회만 나와도 인정)
_NAME_CLASS_PATTERN = re.compile(
    rf"\d+\s*반\s*(?:\d+\s*번)?\s*([{_SURNAMES}][가-힣]{{1,2}})(?![가-힣])"
)
# 5자리 학번
#   유니코드 \b는 한글도 단어 문자로 봐 '20417의'·'학번20417'을 놓치므로 숫자 경계로 본다.
#   앞: 숫자·영문·소수점/쉼표가 아닐 것 (긴 숫자열·'A12345'·'3.14159' 제외)
#   뒤: 숫자·영문·소수부('.5')가 아닐 것, 한글이면 조사·'번'만 허용 ('10000원'·'20000명' 제외)
_STUDENT_NO_PATTERN = re.compile(
    r"(?<![\dA-Za-z.,])\d{5}(?![\dA-Za-z])(?![.,]\d)"
    r"(?!(?![은는이가을를의와과도만에번로으])[가-힣])"
)
# 휴대전화 번호 (구분자: 하이픈·점·공백·유니코드 대시. 앞뒤 숫자 경계로 주민번호 내부 오탐 방지)
_PHONE_SEP = "[-." + chr(0x2010) + chr(0x2011) + chr(0x2012) + chr(0x2013) + chr(0x2014) + r"\s]?"
_PHONE_PATTERN = re.compile(r"(?<!\d)01[016-9]" + _PHONE_SEP + r"\d{3,4}" + _PHONE_SEP + r"\d{4}(?!\d)")
# 주민등록번호
_RRN_PATTERN = re.compile(r"\d{6}[-\s]?[1-4]\d{6}")
# 이메일 주소
# 앞 lookbehind: 로컬부 문자열 중간에서 매번 다시 시작해 O(n^2)로 느려지는 것을 막는다.
_EMAIL_PATTERN = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

# 자동 탐지 시 이름 후보의 최대 개수 (오탐으로 본문이 훼손되는 것을 막기 위한 상한)
_AUTO_NAME_LIMIT = 10


def suggest_mask_candidates(
    texts: list[str], existing: list[str] | None = None
) -> list[str]:
    """생기부 텍스트에서 개인정보로 보이는 표현(이름·학번)을 자동 추출한다.

    - 이름 후보: 성씨 + 1~2 한글, 독립 단어로 등장하며 전체에서 2회 이상 반복하거나,
      (공백 있을 수도 있는) "학생"이 바로 뒤에 이어지는 경우.
    - 학번 후보: 5자리 숫자.
    빈도 높은 순으로 최대 5개, 중복·기존 등록어·불용어는 제외한다.
    """
    existing = [_nfc(e) for e in (existing or [])]
    name_counts: Counter = Counter()
    student_suffix_counts: Counter = Counter()
    number_counts: Counter = Counter()
    particle_seen: set[str] = set()  # 조사가 붙은 형태('김지은은')로도 나온 3글자
    for text in texts:
        if not text:
            continue
        for m in _NAME_PATTERN.findall(text):
            if m not in _NAME_STOPWORDS:
                name_counts[m] += 1
        for m in _NAME_PARTICLE_PATTERN.findall(text):
            if len(m) == 3:
                particle_seen.add(m)
        for m in _NAME_STUDENT_PATTERN.findall(text):
            if m not in _NAME_STOPWORDS:
                student_suffix_counts[m] += 1
        for m in _STUDENT_NO_PATTERN.findall(text):
            number_counts[m] += 1

    def _excluded(word: str) -> bool:
        # 기존 등록어와 포함 관계면 제외 (부분/상위 문자열 모두)
        for e in existing:
            if not e:
                continue
            if word == e or word in e or e in word:
                return True
        return False

    candidates: list[tuple[str, int]] = []
    # 이름은 2회 이상 반복되었거나, "학생"이 바로 뒤에 이어지는 경우 후보로 인정
    # (실제 생기부에서 이름은 반복되거나 "OOO 학생" 형태로 1회만 등장하기도 함)
    # 반복만으로 인정하는 건 문맥 근거가 없는 약한 신호라 3글자만 본다. 2글자 반복('하천 … 하천',
    # '조사 … 조사')은 대부분 일반 명사이므로 'OO 학생' 문맥이 있을 때만 후보로 둔다.
    # 3글자도 '정리한·변화량'처럼 관형형·교과 용어 끝 글자면 조사 붙은 형태가 따로 보일 때만 인정한다.
    all_names = set(name_counts) | set(student_suffix_counts)
    for word in all_names:
        cnt = name_counts.get(word, 0)
        if word in student_suffix_counts:
            ok = True
        else:
            ok = (
                cnt >= 2
                and len(word) == 3
                and _name_ending_ok(word, particle_seen)
                and word[-1] not in _REPEAT_TERM_END
            )
        if ok and not _excluded(word):
            candidates.append((word, max(cnt, student_suffix_counts.get(word, 0))))
    # 학번은 1회라도 등장하면 후보
    for word, cnt in number_counts.items():
        if not _excluded(word):
            candidates.append((word, cnt))

    candidates.sort(key=lambda x: -x[1])
    return [w for w, _ in candidates][:5]


def _nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s) if s else s


def build_mask_map(mask_words: list[str]) -> list[tuple[str, str]]:
    """마스킹 단어 → 치환 토큰 쌍 목록을 만든다. 긴 단어부터 치환되도록 정렬."""
    words = {_nfc(w).strip() for w in mask_words if w and w.strip()}
    # 토큰 문법('《비공개N》')의 일부인 단어는 등록하지 않는다 (복원 시 토큰과 뒤섞임).
    words = {w for w in words if not _is_token_fragment(w)}
    uniq = sorted(words, key=lambda w: (-len(w), w))
    return [(w, f"《비공개{i + 1}》") for i, w in enumerate(uniq)]


# 마스킹 토큰 문법
_TOKEN_TEXT = "《비공개》"
_TOKEN_FRAGMENT_RE = re.compile(r"《?비공개\d*》?")
_STD_TOKEN_RE = re.compile(r"《비공개(\d+)》")
# 모델이 살짝 변형한 토큰까지 허용: '《비공개 1》', '<<비공개1>>', '〈비공개1〉', '(비공개1)', '비공개1는'
# 괄호 '()'·'[]'는 원문의 '학생(《비공개2》)' 같은 괄호를 먹을 수 있어 제외한다.
_OPEN = "《〈<＜«‹「『"
_CLOSE = "》〉>＞»›」』"
_LOOSE_TOKEN_RE = re.compile(
    rf"[{_OPEN}]{{1,2}}\s*비공개\s*(\d+)\s*[{_CLOSE}]{{0,2}}"
    # 괄호 없는 형태는 '비공개1는'·'비공개1》'처럼 붙여 쓴 경우만 복원한다. 원문의 '비공개 2회'
    # (띄어쓰기·단위 명사)를 이름으로 바꾸면 본문이 훼손되므로 복원하지 않는다(경고로 남음).
    rf"|(?<![가-힣])비공개(\d+)(?!\d)"
    rf"(?:\s*[{_CLOSE}]{{1,2}}|(?=[은는이가을를의와과도만에로으께랑]|[^가-힣]|$))"
)
# 복원 후에도 남은 토큰 흔적 탐지용
_LEFTOVER_TOKEN_RE = re.compile(r"비공개\s?\d+")


def _is_token_fragment(word: str) -> bool:
    """'비공개'·'비공개3'·'《비공개3》'처럼 토큰 자체로 읽히는 단어인지 (등록 제외 대상)."""
    if not word:
        return False
    return bool(_TOKEN_FRAGMENT_RE.fullmatch(word))


def _overlaps_token_text(word: str) -> bool:
    """'공개'·'《'처럼 토큰 글자의 일부인 단어인지 (마스킹은 하되 경고 대상)."""
    return bool(word) and word in _TOKEN_TEXT


def find_mask_word_conflicts(mask_words: list[str]) -> list[str]:
    """마스킹 등록어 중 문제가 될 수 있는 항목에 대한 경고 문구 목록을 돌려준다.

    - 토큰 자체로 읽히는 단어('비공개', '비공개3'): build_mask_map에서 제외됨.
    - 토큰 글자의 일부인 단어('공개', '《'): 마스킹은 하지만 경고.
    - 1~2자리 숫자만인 단어: 본문의 모든 해당 숫자(날짜·쪽수 등)가 가려짐.
    """
    warnings: list[str] = []
    for w in sorted({(w or "").strip() for w in mask_words} - {""}):
        if _is_token_fragment(w):
            warnings.append(f"'{w}'는 마스킹 토큰과 겹쳐 등록에서 제외됩니다.")
        elif _overlaps_token_text(w):
            warnings.append(f"'{w}'는 마스킹 토큰 글자와 겹칩니다 — 응답 복원 결과를 확인하세요.")
        elif w.isdigit() and len(w) <= 2:
            warnings.append(f"'{w}'처럼 짧은 숫자는 본문의 모든 같은 숫자를 가립니다.")
    return warnings


def apply_mask(text: str, mask_map: list[tuple[str, str]]) -> str:
    """API 전송 전 개인정보 단어를 토큰으로 치환한다.

    한 번의 정규식 치환(긴 단어 우선 alternation)으로 처리해, 앞서 넣은 토큰 안의
    글자('비공개'·숫자)가 다른 등록어에 다시 치환되는 연쇄 오염을 막는다.
    """
    if not text or not mask_map:
        return text
    # 조합형(NFD, 맥) 본문·등록어도 완성형으로 맞춰야 같은 이름으로 찾는다.
    text = _nfc(text)
    table: dict[str, str] = {}
    for word, token in mask_map:
        word = _nfc(word)
        if word and word not in table and not _is_token_fragment(word):
            table[word] = token
    if not table:
        return text
    pattern = re.compile(
        "|".join(re.escape(w) for w in sorted(table, key=len, reverse=True))
    )
    return pattern.sub(lambda m: table[m.group(0)], text)


def remove_mask(text: str, mask_map: list[tuple[str, str]]) -> str:
    """API 응답에 남은 토큰을 원래 단어로 복원한다.

    표준 토큰 외에 모델이 살짝 바꾼 형태('《비공개 1》', '<<비공개1>>', '〈비공개1〉',
    '비공개1는')도 맵에 있는 번호면 복원한다. 맵에 없는 번호는 그대로 둔다.
    """
    if not text or not mask_map:
        return text
    by_num: dict[int, str] = {}
    exact: dict[str, str] = {}
    for word, token in mask_map:
        m = _STD_TOKEN_RE.fullmatch(token or "")
        if m:
            by_num.setdefault(int(m.group(1)), word)
        elif token:
            exact.setdefault(token, word)
    if exact:
        pat = re.compile("|".join(re.escape(t) for t in sorted(exact, key=len, reverse=True)))
        text = pat.sub(lambda m: exact[m.group(0)], text)
    if by_num:
        def _restore(m: re.Match) -> str:
            num = next(g for g in m.groups() if g is not None)
            word = by_num.get(int(num))
            return word if word is not None else m.group(0)

        # 표준 토큰을 먼저 정확히 복원하고, 남은 변형 토큰만 느슨하게 복원한다.
        text = _STD_TOKEN_RE.sub(_restore, text)
        text = _LOOSE_TOKEN_RE.sub(_restore, text)
    return text


def find_unrestored_tokens(text: str) -> list[str]:
    """복원 후에도 남은 '비공개N' 형태의 토큰 흔적을 찾아 돌려준다 (검증·경고용)."""
    return _LEFTOVER_TOKEN_RE.findall(text or "")


def mask_findings(
    findings: list[dict], mask_map: list[tuple[str, str]]
) -> list[dict]:
    """검출 목록의 모든 문자열 필드를 마스킹한 새 목록을 반환한다.

    word뿐 아니라 reason·basis·suggestion_1·suggestion_2 등 모든 문자열 값을
    치환한다. 문자열이 아닌 값은 그대로 두며, 입력은 변형하지 않는다.
    """
    return [
        {
            k: (apply_mask(v, mask_map) if isinstance(v, str) else v)
            for k, v in f.items()
        }
        for f in findings
    ]


def _is_cluster_continuation(ch: str) -> bool:
    """결합 문자·조합형 한글 중성/종성처럼 앞 글자에 붙는 문자인지."""
    cp = ord(ch)
    return (
        unicodedata.combining(ch) != 0
        or 0x1160 <= cp <= 0x11FF
        or 0xD7B0 <= cp <= 0xD7FF
    )


def _nfkc_with_map(text: str) -> tuple[str, list[int], list[int]]:
    """NFKC 정규화 문자열과, 정규화 문자 위치 → 원문 [시작, 끝) 위치 대응표를 만든다.

    전각 숫자·전각 @·조합형 한글 등을 정규화해 패턴을 찾고, 결과는 원문 구간으로
    되돌려 원문 그대로의 표현을 마스킹할 수 있게 한다.
    """
    out: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    i, n = 0, len(text)
    while i < n:
        j = i + 1
        while j < n and _is_cluster_continuation(text[j]):
            j += 1
        norm = unicodedata.normalize("NFKC", text[i:j])
        for ch in norm:
            out.append(ch)
            starts.append(i)
            ends.append(j)
        i = j
    return "".join(out), starts, ends


def _orig_span(starts: list[int], ends: list[int], s: int, e: int) -> tuple[int, int]:
    """정규화 문자열의 [s, e) 구간을 원문 구간으로 바꾼다."""
    return starts[s], ends[e - 1]


def _name_ending_ok(word: str, particle_seen: set[str]) -> bool:
    """3글자 이름 후보의 끝 글자가 조사·어미처럼 보이지 않는지 판정한다."""
    if len(word) != 3:
        return True
    last = word[-1]
    if last in _HARD_END:
        return False
    if last in _SOFT_END and word not in particle_seen:
        return False
    return True


def _collect_context(norm: str, strong_ctx: set, title_ctx: set, open_title: set) -> None:
    """이름표·학반·'OOO 학생/군/양' 문맥의 이름 후보를 모은다 (정규화 문자열 기준)."""
    for m in _NAME_TITLE_PATTERN.finditer(norm):
        w = m.group(1) or m.group(2)
        if w:
            title_ctx.add(w)
    # 이름표('이름: OOO')·학반 표기('3학년 2반 OOO')는 1회만 나와도 이름으로 본다.
    # 수행평가 제출물은 표지에 이름이 한 번만 적히는 경우가 많다.
    for pattern in (_NAME_LABEL_PATTERN, _NAME_CLASS_PATTERN):
        for m in pattern.finditer(norm):
            strong_ctx.add(m.group(1))
    # 성씨 목록에 없는 이름(채수아·표지민)도 이름표 바로 뒤면 인정한다(거부 조건은 별도).
    for m in _NAME_LABEL_OPEN_PATTERN.finditer(norm):
        w = m.group(2)
        if w and _open_label_name_ok(w, bool(m.group(1))):
            strong_ctx.add(w)
    for m in _NAME_TITLE_OPEN_PATTERN.finditer(norm):
        # 닫힌 목록 성씨 3자는 위 title_ctx가 맡는다(여기는 목록 밖 성씨·복성만).
        if m.group(1) and (len(m.group(1)) == 4 or m.group(1)[0] not in _SURNAMES):
            open_title.add(m.group(1))
    # '학생 박서연은' — '학생' 뒤 3자 이름. 같은 거부 규칙(_open_title_name_ok)으로 거른다.
    for m in _NAME_AFTER_TITLE_PATTERN.finditer(norm):
        w = m.group(1)
        if w not in _AFTER_TITLE_STOPWORDS:
            open_title.add(w)
    # '지우 학생은 … 지우는 …' — 성 없는 두 글자 이름(같은 글에 조사 붙은 꼴이 따로 있어야 함).
    for m in _GIVEN2_TITLE_PATTERN.finditer(norm):
        w = m.group(1)
        if _given2_ok(w) and re.search(
            rf"(?<![가-힣]){re.escape(w)}{_GIVEN2_PARTICLES}(?![가-힣])", norm
        ):
            strong_ctx.add(w)
    # '홍 길동 학생', '이름: 김 민준' — 성과 이름 사이 한 칸. 띄운 꼴(+ 글에 붙여 쓴 꼴이 있으면 그것도).
    for pattern in (_SPACED_NAME_TITLE_PATTERN, _SPACED_NAME_LABEL_PATTERN):
        for m in pattern.finditer(norm):
            sur, given = m.group(1), m.group(2)
            if not _given2_ok(given):
                continue
            strong_ctx.add(f"{sur} {given}")
            if re.search(rf"(?<![가-힣]){sur}{given}", norm):
                strong_ctx.add(sur + given)


def _score_context(strong_ctx: set, title_ctx: set, open_title: set, particle_seen: set) -> dict[str, int]:
    """문맥 후보에서 일반어·관형형·교과 용어를 거르고 이름으로 볼 것만 {이름: 3}으로 돌려준다."""
    scored: dict[str, int] = {}
    for w in strong_ctx:
        if not _looks_like_common_word(w) and (len(w) != 3 or w[-1] not in _HARD_END):
            scored[w] = 3
    for w in title_ctx:
        if w in scored or _looks_like_common_word(w) or w in _TITLE_STOPWORDS:
            continue
        # 'OOO 학생'은 문맥이 있으므로 '지은·하은' 같은 끝 글자는 허용하되,
        # '성실한·우수한 학생' 같은 관형형(-한)과 조사·어미 끝 글자, '어려운·한국인' 같은
        # 이름 끝과 겹치는 관형형은 거부한다.
        if len(w) == 3 and (
            w[-1] in _HARD_END
            or w[-1] in _GROUP_END
            or _ambiguous_adnominal(w)
            or (w[-1] in "한는던된할른런" and w not in particle_seen)
        ):
            continue
        scored[w] = 3
    for w in open_title:
        if w not in scored and _open_title_name_ok(w, particle_seen):
            scored[w] = 3
    return scored


def find_context_names(texts: list[str]) -> list[str]:
    """문맥 근거(이름표·학반·'OOO 학생/군/양')가 있는 이름만 돌려준다 (반복 빈도는 보지 않음).

    닫힌 성씨 목록 밖 이름(채하은·천서윤)과 이름표 뒤 2글자 이름('이름: 하은')도 잡는다.
    """
    strong_ctx: set[str] = set()
    title_ctx: set[str] = set()
    open_title: set[str] = set()
    particle_seen: set[str] = set()
    for text in texts or []:
        if not text:
            continue
        norm, _s, _e = _nfkc_with_map(text)
        for m in _NAME_PARTICLE_PATTERN.finditer(norm):
            if len(m.group(1)) == 3:
                particle_seen.add(m.group(1))
        for m in _NAME_I_SUFFIX_PATTERN.finditer(norm):
            particle_seen.add(m.group(1))
        _collect_context(norm, strong_ctx, title_ctx, open_title)
    scored = _score_context(strong_ctx, title_ctx, open_title, particle_seen)
    return sorted(scored, key=lambda w: (-len(w), w))


def detect_pii(texts: list[str], existing: list[str] | None = None) -> list[str]:
    """전송 텍스트에서 개인정보로 판단되는 표현을 보수적으로 탐지한다.

    - 인명(문맥 강도 순으로 채택):
      3: 이름표('이름: OOO')·학반 표기('2반 OOO')·'OOO 학생/군/양' — 2~3글자.
      2: 한 텍스트 안에서 2회 이상 반복된 3글자(조사 붙은 형태 포함).
      1: 서로 다른 텍스트 2개 이상에 등장한 3글자(전체 텍스트의 절반 이하일 때만).
      빈도는 텍스트별로 세며(합산 X), 일괄 처리처럼 텍스트가 4개 이상인데 절반 넘는
      텍스트에 공통으로 나오는 말은 템플릿 문구로 보고 제외한다. 2글자는 문맥 근거가
      있을 때만, 조사·어미로 끝나는 3글자('오차를·조사해·신호의')는 제외한다.
    - 학번: 5자리 숫자. 전화번호·주민등록번호·이메일: 패턴 일치 전부 (상한 없음).
      전각 숫자·전각 @ 등은 NFKC 정규화 후 찾되 원문 표기 그대로 돌려준다.
    이미 등록된 단어(existing)와 포함 관계인 표현은 제외하며,
    긴 표현이 먼저 치환되도록 길이 내림차순으로 반환한다.
    """
    existing = [_nfc(e) for e in (existing or [])]
    texts = [t for t in (texts or []) if t]
    n_texts = len(texts)

    per_text_counts: list[Counter] = []
    particle_seen: set[str] = set()
    strong_ctx: set[str] = set()  # 이름표·학반
    title_ctx: set[str] = set()  # 학생/군/양
    open_title: set[str] = set()  # 닫힌 목록 밖 성씨 + '학생'
    others: list[str] = []

    for text in texts:
        norm, starts, ends = _nfkc_with_map(text)
        counts: Counter = Counter()
        for m in _NAME_PATTERN.finditer(norm):
            w = m.group(0)
            if len(w) == 3:
                counts[w] += 1
        # 조사가 붙은 형태도 같은 이름의 출현으로 센다 (김철수는/김철수가 → 2회)
        for m in _NAME_PARTICLE_PATTERN.finditer(norm):
            w = m.group(1)
            if len(w) == 3:
                counts[w] += 1
                particle_seen.add(w)
        # '홍길동이는·홍길동이가'(이름+이+조사)도 같은 이름의 출현으로 센다
        for m in _NAME_I_SUFFIX_PATTERN.finditer(norm):
            counts[m.group(1)] += 1
            particle_seen.add(m.group(1))
        per_text_counts.append(counts)
        _collect_context(norm, strong_ctx, title_ctx, open_title)
        for pattern in (
            _STUDENT_NO_PATTERN,
            _PHONE_PATTERN,
            _RRN_PATTERN,
            _EMAIL_PATTERN,
        ):
            for m in pattern.finditer(norm):
                s, e = _orig_span(starts, ends, m.start(), m.end())
                others.append(text[s:e])
        # 별명(따옴표 안 낱말 — "별명은 '짱구'", "'꼬마박사'라는 별명")
        for pattern in _NICKNAME_PATTERNS:
            for m in pattern.finditer(norm):
                s, e = _orig_span(starts, ends, m.start(1), m.end(1))
                nick = text[s:e].strip()
                if len(nick) >= 2:
                    others.append(nick)

    def _excluded(word: str) -> bool:
        # 기존 등록어와 포함 관계면 제외 (부분/상위 문자열 모두)
        for e in existing:
            if not e:
                continue
            if word == e or word in e or e in word:
                return True
        return False

    max_count: Counter = Counter()
    doc_freq: Counter = Counter()
    for counts in per_text_counts:
        for w, c in counts.items():
            doc_freq[w] += 1
            if c > max_count[w]:
                max_count[w] = c

    scored: dict[str, int] = _score_context(strong_ctx, title_ctx, open_title, particle_seen)
    template_cut = n_texts // 2 if n_texts >= 4 else None
    for w in set(max_count):
        if w in scored or _looks_like_common_word(w):
            continue
        if not _name_ending_ok(w, particle_seen):
            continue
        df = doc_freq[w]
        if template_cut is not None and df > template_cut:
            continue  # 여러 학생 텍스트에 공통인 템플릿 문구
        if max_count[w] >= 2:
            scored[w] = 2
        elif df >= 2:
            scored[w] = 1

    name_limit = max(_AUTO_NAME_LIMIT, 2 * n_texts)
    names = [
        w
        for w in sorted(
            scored,
            key=lambda w: (-scored[w], -max_count.get(w, 0), -doc_freq.get(w, 0), w),
        )
        if not _excluded(w)
    ][:name_limit]

    found: list[str] = names + [w for w in others if not _excluded(w)]
    found = [w for w in found if w and not _is_token_fragment(w)]
    ordered = sorted(set(found), key=lambda w: (-len(w), w))
    # 서로 포함 관계인 탐지 결과는 긴 쪽만 남긴다 (예: 주민번호 안에서 잡힌 전화번호 오탐).
    result: list[str] = []
    for w in ordered:
        if not any(w in longer for longer in result):
            result.append(w)
    return result


def _norm_word(w) -> str:
    return unicodedata.normalize("NFC", str(w or "")).strip()


def filter_auto_words(words, exclude) -> list[str]:
    """자동 탐지 결과에서 교사가 '마스킹 안 함'으로 고른 표현을 뺀다 (NFC·앞뒤 공백 무시, 순서 유지)."""
    ex = {_norm_word(e) for e in (exclude or ()) if _norm_word(e)}
    return [w for w in (words or []) if _norm_word(w) and _norm_word(w) not in ex]


# 명단·파일명에서 이름이 아닌 흔한 한글 토막
_ROSTER_STOP = frozenset(
    {
        "학생", "학년", "수정본", "원문", "세특", "검토", "결과", "초안", "생기부", "명단", "파일",
        "자율", "자치", "동아리", "진로", "행특", "행동특성", "종합의견", "창체", "과목", "교과",
        "국어", "수학", "영어", "과학", "사회", "한국사", "체육", "음악", "미술", "기술", "가정",
        "정보", "물리", "화학", "생명", "지구", "윤리", "지리", "역사", "경제", "정치", "최종",
        "복사본", "사본", "새파일", "제출", "보고서", "번호", "이름", "성명", "비공개",
    }
)
_ROSTER_NAME_RE = re.compile(r"(?<![가-힣])[가-힣]{2,4}(?![가-힣])")


def register_roster_names(names) -> list[str]:
    """명단·파일명에서 항상 마스킹할 이름을 뽑는다.

    각 항목은 '김철수', '10203 김철수', '3반_김철수_세특.txt', 'C:/x/김철수.hwp' 형식 모두 가능.
    경로·확장자를 떼고 NFC 정규화한 뒤 경계가 분명한 한글 2~4자 토막만 이름으로 본다.
    흔한 낱말(학생·수정본·과목명 등)·토큰 문법('비공개')은 제외하고, 중복 없이 입력 순서로 돌려준다.
    """
    out: list[str] = []
    for raw in names or []:
        s = unicodedata.normalize("NFC", str(raw or ""))
        s = re.split(r"[\\/]", s)[-1]
        s = re.sub(r"\.[A-Za-z0-9]{1,6}$", "", s)
        for m in _ROSTER_NAME_RE.finditer(s):
            w = m.group(0)
            if w in _ROSTER_STOP or w in _NAME_STOPWORDS or _is_token_fragment(w):
                continue
            if w not in out:
                out.append(w)
    return out


def extend_mask_map(
    texts: list[str],
    base_map: list[tuple[str, str]],
    enabled: bool = True,
    exclude=None,
) -> tuple[list[tuple[str, str]], list[str]]:
    """base_map에 자동 탐지 항목을 덧붙인 확장 맵과, 새로 추가된 표현 목록을 반환한다.

    exclude: 자동 탐지에서 빼라고 교사가 고른 표현(생략 시 기존 동작과 같음).
    """
    if not enabled:
        return base_map, []
    existing = [w for w, _ in base_map]
    detected = detect_pii(texts, existing=existing)
    if exclude:
        detected = filter_auto_words(detected, exclude)
    if not detected:
        return base_map, []
    # base_map이 이미 쓰고 있는 토큰 번호 뒤를 이어서 부여한다 (번호 충돌 방지).
    used = [int(m.group(1)) for _, t in base_map if (m := _STD_TOKEN_RE.fullmatch(t or ""))]
    start = max([len(base_map)] + used)
    extended = list(base_map) + [
        (w, f"《비공개{start + i + 1}》") for i, w in enumerate(detected)
    ]
    extended.sort(key=lambda pair: len(pair[0]), reverse=True)
    return extended, detected


SCHOOL_PLACEHOLDER = "《학교》"


def mask_school_names(text: str, placeholder: str = SCHOOL_PLACEHOLDER) -> str:
    """학교명(scan_identifying_risks가 '학교명 의심'으로 잡는 표현)을 placeholder로 바꾼다.

    복원 맵이 없는 일방향 가림 — 앞 장 꼬리 문맥처럼 응답에 되돌릴 필요가 없는 곳에만 쓴다.
    """
    text = text or ""
    if not text:
        return text
    # core.privacy가 이 모듈을 import하므로 순환을 피해 함수 안에서 가져온다.
    from core.privacy import KIND_SCHOOL, scan_identifying_risks

    spans = [(r["start"], r["end"]) for r in scan_identifying_risks(text) if r["kind"] == KIND_SCHOOL]
    for s, e in sorted(spans, reverse=True):
        text = text[:s] + placeholder + text[e:]
    return text


def merge_mask_maps(
    primary: list[tuple[str, str]], extra: list[tuple[str, str]]
) -> list[tuple[str, str]]:
    """primary의 (단어, 토큰)을 그대로 유지하고, extra에만 있는 단어를 새 번호로 덧붙인다.

    생성 때 만든 맵(primary)으로 마스킹해 둔 맥락의 토큰 번호가 이후 작업(재생성 등)에서도
    같은 단어로 복원되게 하면서, 그 뒤 새로 등록된 단어(extra)도 함께 가린다.
    """
    primary = [(w, t) for w, t in (primary or []) if w and t]
    have = {w for w, _ in primary}
    used = [int(m.group(1)) for _, t in primary if (m := _STD_TOKEN_RE.fullmatch(t or ""))]
    nxt = max([len(primary)] + used)
    merged = list(primary)
    for w, _t in extra or []:
        if w and w not in have and not _is_token_fragment(w):
            nxt += 1
            merged.append((w, f"《비공개{nxt}》"))
            have.add(w)
    merged.sort(key=lambda pair: len(pair[0]), reverse=True)
    return merged


def remove_mask_deep(obj, mask_map: list[tuple[str, str]]):
    """중첩 구조(dict/list) 안의 모든 문자열에서 마스킹 토큰을 원래 단어로 되돌린다.

    품질 진단처럼 응답이 자유 서술 JSON이라 모델이 마스킹 토큰을 그대로 인용할 수
    있는 경우에 쓴다. 원본 구조는 바꾸지 않고 새 객체를 반환한다.
    """
    if isinstance(obj, str):
        return remove_mask(obj, mask_map)
    if isinstance(obj, dict):
        return {k: remove_mask_deep(v, mask_map) for k, v in obj.items()}
    if isinstance(obj, list):
        return [remove_mask_deep(v, mask_map) for v in obj]
    return obj
