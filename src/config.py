"""파이프라인 전역 상수.

민감정보(이메일, API 키, 폴더 ID 등)는 절대 여기에 두지 않는다.
모든 값은 환경변수 / GitHub Secrets 에서 읽는다.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

VERSION = "1.0.0"

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = REPO_ROOT / "config"
HS_CODES_PATH = CONFIG_DIR / "hs_codes.json"

# Google Drive 섹터 폴더 (루트 '주식자료' 아래)
DRIVE_ROOT_FOLDER_NAME = "주식자료"
SECTORS = ["반도체", "전력·신재생", "방산", "바이오", "우라늄"]

# Google Drive API 로 큰 파일을 바로 내려받기 어려워지는 기준 (64MB)
DRIVE_DOWNLOAD_LIMIT_BYTES = 64 * 1024 * 1024

# ---------------------------------------------------------------------------
# 티커 최소 데이터 검증 기준 (껍데기 ZIP 차단)
# ---------------------------------------------------------------------------
MIN_OK_ITEMS = {"US": 4, "KR": 3}
MIN_PRICE_ROWS = 20
US_PRICE_KEY = "yf_price_history"
KR_PRICE_KEY = "kr_price_history"
US_CORE_FINANCIAL_KEYS = (
    "yf_income_annual",
    "yf_balance_annual",
    "yf_cashflow_annual",
)
KR_CORE_FINANCIAL_KEYS = (
    "dart_financials_annual",
    "dart_financials_quarterly",
    "kr_quote",
)

# 가격 이력 기간
PRICE_PERIOD_YEARS = 5

# HTTP 타임아웃
HTTP_TIMEOUT = 20
TRADE_API_TIMEOUT = 15
FMP_API_TIMEOUT = 15
DART_TIMEOUT = 25
NAVER_TIMEOUT = 15
SEC_MIN_INTERVAL_SECONDS = 0.15  # SEC EDGAR 요청 간 최소 간격 (10 req/s 제한 대비)

NAVER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Referer": "https://finance.naver.com/",
}

# 요약/리포트에서 비밀값이 새지 않도록 마스킹할 쿼리 파라미터 이름
SECRET_QUERY_PARAMS = (
    "crtfc_key",
    "servicekey",
    "apikey",
    "api_key",
    "key",
    "token",
    "access_token",
)


def zip_filename(ticker: str, when: datetime) -> str:
    """티커별 ZIP 파일명: {TICKER}_{YYYYMMDD}-{HHMM}.zip"""
    return f"{ticker.upper()}_{when:%Y%m%d-%H%M}.zip"
