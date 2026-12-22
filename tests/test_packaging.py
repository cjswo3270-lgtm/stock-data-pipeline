import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config import DRIVE_DOWNLOAD_LIMIT_BYTES  # noqa: E402
from src.models import ItemResult  # noqa: E402
from src.packaging import build_zip, check_large_file_warning, validate_bundle  # noqa: E402
from src.utils import md5_file  # noqa: E402


def _us_items(price_rows=260, include_income=True, extra_ok=0):
    items = [
        ItemResult("yf_price_history", "주가 이력", "yfinance", "ok" if price_rows > 0 else "empty", records=price_rows),
        ItemResult("yf_profile", "프로필", "yfinance", "ok", records=1),
        ItemResult("yf_valuation", "밸류", "yfinance", "ok", records=10),
        ItemResult("yf_income_annual", "손익(연간)", "yfinance", "ok" if include_income else "empty", records=5 if include_income else 0),
        ItemResult("yf_balance_annual", "재무상태(연간)", "yfinance", "ok", records=3),
        ItemResult("yf_cashflow_annual", "현금흐름(연간)", "yfinance", "ok", records=4),
    ]
    for i in range(extra_ok):
        items.append(ItemResult(f"extra_{i}", "추가", "test", "ok", records=1))
    return items


def test_valid_bundle_passes_validation():
    v = validate_bundle(_us_items(), "US")
    assert v.ok is True
    assert v.reasons == []
    assert v.ok_items >= 4


def test_paper_zip_blocked_when_no_price_data():
    """상장폐지/오타 티커: 가격 0건 + 대부분 빈 항목이면 껍데기 ZIP 으로 차단."""
    items = [
        ItemResult("yf_price_history", "주가 이력", "yfinance", "empty", detail="가격 이력 없음"),
        ItemResult("yf_profile", "프로필", "yfinance", "empty"),
        ItemResult("yf_valuation", "밸류", "yfinance", "empty"),
        ItemResult("yf_income_annual", "손익", "yfinance", "empty"),
        ItemResult("sec_annual_report", "연차보고서", "SEC EDGAR", "empty"),
    ]
    v = validate_bundle(items, "US")
    assert v.ok is False
    joined = " ".join(v.reasons)
    assert "가격 이력 부족" in joined
    assert "수집 항목 부족" in joined
    assert "핵심 재무/시세 데이터 없음" in joined
    assert v.checks["yf_price_history>=20rows"] is False


def test_price_rows_below_minimum_invalid():
    v = validate_bundle(_us_items(price_rows=19), "US")
    assert v.ok is False
    assert any("가격 이력 부족" in r for r in v.reasons)


def test_kr_validation_requires_core_market_data():
    items = [
        ItemResult("kr_price_history", "주가 이력", "kr", "ok", records=500),
        ItemResult("kr_investor_flows", "수급", "kr", "ok", records=20),
        ItemResult("dart_company", "회사", "OpenDART", "ok", records=1),
    ]
    v = validate_bundle(items, "KR")
    assert v.ok is False
    assert any("핵심 재무/시세 데이터 없음" in r for r in v.reasons)

    ok_items = items + [ItemResult("kr_quote", "시세", "Naver", "ok", records=5)]
    assert validate_bundle(ok_items, "KR").ok is True


def test_build_zip_creates_zip_with_files_and_md5(tmp_path):
    bundle = tmp_path / "bundle"
    (bundle / "us").mkdir(parents=True)
    (bundle / "us" / "a.json").write_text('{"a": 1}', encoding="utf-8")
    (bundle / "report.md").write_text("# AAPL\n", encoding="utf-8")
    (bundle / ".hidden").write_text("skip", encoding="utf-8")

    zip_path = tmp_path / "out" / "AAPL_20261222-1700.zip"
    info = build_zip(bundle, zip_path)

    assert zip_path.exists()
    assert info["file_count"] == 2
    assert info["size_bytes"] == zip_path.stat().st_size
    assert info["md5"] == md5_file(zip_path)
    with zipfile.ZipFile(zip_path) as zf:
        names = sorted(zf.namelist())
    assert names == ["report.md", "us/a.json"]


def test_large_file_warning_threshold():
    # 정확히 64MB 는 경고 없음
    assert check_large_file_warning(DRIVE_DOWNLOAD_LIMIT_BYTES, "big.zip") is None
    # 64MB + 1바이트 → 경고
    warn = check_large_file_warning(DRIVE_DOWNLOAD_LIMIT_BYTES + 1, "big.zip")
    assert warn is not None
    assert "64MB" in warn
    assert "분할" in warn and "공유 링크" in warn and "Colab" in warn
    # None 도 경고 없음
    assert check_large_file_warning(None, "x.zip") is None
