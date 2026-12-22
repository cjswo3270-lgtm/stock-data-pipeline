"""티커 파싱과 시장(US/KR) 판별."""

from __future__ import annotations

import re

_KR_TICKER_RE = re.compile(r"^\d{6}$")
_US_TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,9}$")
_KR_SUFFIX_RE = re.compile(r"\.(KS|KQ)$", re.IGNORECASE)


def parse_tickers(raw: str) -> list[str]:
    """쉼표/공백/세미콜론으로 구분된 티커 입력을 정규화한다.

    - 대문자로 통일
    - 한국 티커의 .KS/.KQ 접미사 제거 (예: 005930.KS -> 005930)
    - 중복 제거 (입력 순서 유지)
    """
    if not raw:
        return []
    tokens = re.split(r"[,\s;]+", str(raw).strip())
    out: list[str] = []
    for token in tokens:
        t = token.strip()
        if not t:
            continue
        t = _KR_SUFFIX_RE.sub("", t).upper()
        if t and t not in out:
            out.append(t)
    return out


def is_valid_ticker(ticker: str) -> bool:
    t = (ticker or "").strip().upper()
    if not t:
        return False
    if _KR_TICKER_RE.match(t):
        return True
    if t.isdigit():
        return False  # 6자리가 아닌 숫자 티커는 한국 종목코드 오타 가능성
    return bool(_US_TICKER_RE.match(t))


def detect_market(ticker: str) -> str:
    """6자리 숫자(또는 .KS/.KQ)는 한국, 그 외는 미국."""
    t = (ticker or "").strip().upper()
    if _KR_TICKER_RE.match(_KR_SUFFIX_RE.sub("", t)):
        return "KR"
    return "US"


def resolve_market(ticker: str, mode: str = "auto") -> str:
    m = (mode or "auto").strip().upper()
    if m in ("US", "KR"):
        return m
    return detect_market(ticker)


def exchange_suffix(ticker: str) -> str:
    """yfinance 조회용 심볼. 한국 6자리 코드는 .KS/.KQ 없이도 조회되지만 KOSPI/KOSDAQ 구분을 위해 그대로 둔다."""
    return ticker
