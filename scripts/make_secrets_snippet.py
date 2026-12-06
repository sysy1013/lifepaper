# -*- coding: utf-8 -*-
"""private/school_guide.txt → private/school_guide.secrets.toml (Streamlit Secrets 붙여넣기용).

만든 파일에는 `SCHOOL_GUIDE = \"\"\"...\"\"\"` 한 항목만 들어간다. 그 내용을 Streamlit Cloud의
App settings → Secrets에 그대로 붙여 넣으면 된다(기존 키 아래에 추가).

- 지침 본문은 화면에 출력하지 않는다(글자 수·줄 수만 알려 준다).
- 백슬래시·큰따옴표·제어 문자를 TOML 기본 문자열 규칙대로 이스케이프하고 tomllib로 왕복 검증한다.
- --exclude 이름 (여러 번 가능): 그 이름이 든 줄을 빼고 만든다(학교명 등).

사용: py -3.13 scripts/make_secrets_snippet.py [--src 경로] [--out 경로] [--exclude 이름 ...]
"""
from __future__ import annotations

import argparse
import os
import sys
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_SRC = os.path.join(ROOT, "private", "school_guide.txt")
DEFAULT_OUT = os.path.join(ROOT, "private", "school_guide.secrets.toml")
KEY = "SCHOOL_GUIDE"


def toml_escape(text: str) -> str:
    """TOML 여러 줄 기본 문자열(\"\"\"...\"\"\") 본문으로 안전하게 바꾼다."""
    out = []
    for ch in text:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')  # 삼중 따옴표가 생기지 않게 모든 따옴표를 이스케이프
        elif ch in "\n\t":
            out.append(ch)
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04X}")
        else:
            out.append(ch)
    return "".join(out)


def build_snippet(text: str, exclude=()) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("")
    names = [n.strip() for n in exclude if n and n.strip()]
    if names:
        text = "\n".join(ln for ln in text.split("\n") if not any(n in ln for n in names))
    text = text.strip("\n")
    # 여는 따옴표 바로 뒤 줄바꿈은 TOML이 버린다 → 본문이 줄바꿈으로 시작해도 그대로 보존됨
    return f'{KEY} = """\n{toml_escape(text)}"""\n', text


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--src", default=DEFAULT_SRC)
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--exclude", action="append", default=[])
    args = ap.parse_args(argv)
    try:
        with open(args.src, encoding="utf-8-sig") as f:
            raw = f.read()
    except OSError:
        print("지침 파일을 찾을 수 없습니다.", file=sys.stderr)
        return 1
    snippet, expected = build_snippet(raw, args.exclude)
    parsed = tomllib.loads(snippet)
    if parsed.get(KEY) != expected:
        print("TOML 왕복 검증 실패 — 파일을 만들지 않았습니다.", file=sys.stderr)
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        f.write(snippet)
    print(
        f"OK: {KEY} {len(expected)}자 / {expected.count(chr(10)) + 1}줄 → {os.path.relpath(args.out, ROOT)}"
        " (TOML 왕복 검증 통과, 내용은 출력하지 않음)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
