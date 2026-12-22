import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config import zip_filename  # noqa: E402
from src.tickers import detect_market, is_valid_ticker, parse_tickers, resolve_market  # noqa: E402
from datetime import datetime  # noqa: E402


def test_parse_tickers_normalizes_and_dedupes():
    assert parse_tickers(" aapl, MSFT  nvda ; aapl ") == ["AAPL", "MSFT", "NVDA"]
    assert parse_tickers("005930.KS, 000660.kq, 042700") == ["005930", "000660", "042700"]
    assert parse_tickers("") == []


def test_market_detection():
    assert detect_market("005930") == "KR"
    assert detect_market("005930.KS") == "KR"
    assert detect_market("AAPL") == "US"
    assert detect_market("BRK.B") == "US"
    assert resolve_market("AAPL", "KR") == "KR"
    assert resolve_market("005930", "auto") == "KR"
    assert resolve_market("AAPL", "auto") == "US"


def test_valid_ticker():
    assert is_valid_ticker("AAPL") and is_valid_ticker("BRK.B") and is_valid_ticker("005930")
    assert not is_valid_ticker("AAPL$") and not is_valid_ticker("12345")


def test_zip_filename_pattern():
    name = zip_filename("aapl", datetime(2026, 12, 22, 17, 5))
    assert name == "AAPL_20261222-1705.zip"
