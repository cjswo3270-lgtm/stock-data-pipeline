import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.collectors.base import CollectContext  # noqa: E402
from src.collectors.us_sec import (  # noqa: E402
    SUBMISSIONS_URL,
    TICKERS_URL,
    build_user_agent,
    collect_us_sec,
    detect_reporting_profile,
    extract_risk_factors,
    html_to_text,
)


def _submissions_20f(with_6k=True):
    forms = ["20-F", "6-K"] if with_6k else ["20-F"]
    accessions = ["0000000001-26-000001"] + (["0000000001-26-000002"] if with_6k else [])
    dates = ["2026-03-15", "2026-11-01"][: len(forms)]
    reports = ["2025-12-31", "2026-09-30"][: len(forms)]
    docs = ["ctst-20251231.htm", "exhibit6k.htm"][: len(forms)]
    return {
        "name": "Canadian Test Inc.",
        "tickers": ["CTST"],
        "exchanges": ["NYSE"],
        "sic": "7372",
        "sicDescription": "Prepackaged Software",
        "filings": {
            "recent": {
                "form": forms,
                "accessionNumber": accessions,
                "filingDate": dates,
                "reportDate": reports,
                "primaryDocument": docs,
                "primaryDocDescription": ["20-F"] * len(forms),
            }
        },
    }


FPI_20F_HTML = """
<html><body>
<p>UNITED STATES SECURITIES AND EXCHANGE COMMISSION</p>
<h1>FORM 20-F</h1>
<p>Item 3.D. Risk Factors</p>
<p>Our business is subject to many risks, including supply chain and currency risk.</p>
<p>Item 4. Information on the Company</p>
<p>We were founded in 2001 and are headquartered in Toronto.</p>
</body></html>
"""

INTERIM_6K_HTML = "<html><body><p>FORM 6-K — Interim results for the six months ended September 30, 2026.</p></body></html>"


def test_build_user_agent_requires_email():
    ua = build_user_agent("sec@example.com")
    assert ua.startswith("stock-data-pipeline/") and "sec@example.com" in ua
    try:
        build_user_agent("")
        assert False, "빈 이메일은 ValueError 여야 함"
    except ValueError:
        pass


def test_fpi_20f_profile_detection():
    profile = detect_reporting_profile(_submissions_20f())
    assert profile.is_fpi is True
    assert profile.annual_kind == "20-F"
    assert profile.annual.form == "20-F"
    assert profile.interim is not None and profile.interim.form == "6-K"
    assert profile.quarterly is None


def test_10k_profile_detection():
    subs = {
        "filings": {
            "recent": {
                "form": ["10-Q", "10-K"],
                "accessionNumber": ["0001-26-000002", "0001-26-000001"],
                "filingDate": ["2026-08-01", "2026-02-20"],
                "reportDate": ["2026-06-30", "2025-12-31"],
                "primaryDocument": ["q.htm", "k.htm"],
                "primaryDocDescription": ["", ""],
            }
        }
    }
    profile = detect_reporting_profile(subs)
    assert profile.is_fpi is False
    assert profile.annual_kind == "10-K"
    assert profile.quarterly.form == "10-Q"


def test_risk_factors_10k_and_missing():
    text = (
        "Item 1. Business\nWe make widgets.\n"
        "Item 1A. Risk Factors\nWe face intense competition.\nSupply chain risk.\n"
        "Item 1B. Unresolved Staff Comments\nNone.\n"
        "Item 2. Properties\nWe lease offices."
    )
    rf = extract_risk_factors(text, is_fpi=False, form="10-K")
    assert rf is not None
    assert "intense competition" in rf
    assert "Unresolved Staff Comments" not in rf
    assert "lease offices" not in rf
    assert extract_risk_factors("no headings here", form="10-K") is None


def test_risk_factors_skips_table_of_contents_and_picks_body():
    text = (
        "TABLE OF CONTENTS\nItem 1A. Risk Factors ... 5\nItem 1B. Unresolved Staff Comments ... 12\nItem 2. Properties ... 13\n"
        "Item 1. Business\nWe make widgets.\n"
        "Item 1A. Risk Factors\n" + ("We face intense competition and regulatory risk. " * 20) + "\n"
        "Item 1B. Unresolved Staff Comments\nNone.\n"
    )
    rf = extract_risk_factors(text, is_fpi=False, form="10-K")
    assert rf is not None
    assert "intense competition" in rf
    assert "... 5" not in rf
    assert "Unresolved Staff Comments" not in rf


def test_html_to_text_strips_tags_and_scripts():
    txt = html_to_text("<html><head><style>body{}</style><script>alert(1)</script></head><body><p>A&amp;B</p><div>Line2</div></body></html>")
    assert "alert" not in txt and "body{}" not in txt
    assert "A&B" in txt and "Line2" in txt


def test_collect_sec_fpi_20f_small_doc_is_normal(tmp_path):
    """FPI(캐나다 등)는 10-K/10-Q 대신 20-F/6-K → 파일이 작아도 정상 처리(빈 항목 없음)."""
    cik = 1234567
    tickers_map = {"1": {"cik_str": cik, "ticker": "CTST", "title": "Canadian Test Inc."}}
    subs = _submissions_20f(with_6k=True)

    def fake_fetch_json(url, headers=None, timeout=None, params=None):
        assert headers and headers["User-Agent"].startswith("stock-data-pipeline/")
        if url == TICKERS_URL:
            return tickers_map
        if url == SUBMISSIONS_URL.format(cik=cik):
            return subs
        raise AssertionError(f"unexpected json url: {url}")

    def fake_fetch_text(url, headers=None, timeout=None, params=None):
        assert headers and headers["User-Agent"].startswith("stock-data-pipeline/")
        if url.endswith("/ctst-20251231.htm"):
            return FPI_20F_HTML
        if url.endswith("/exhibit6k.htm"):
            return INTERIM_6K_HTML
        raise AssertionError(f"unexpected text url: {url}")

    ctx = CollectContext(
        ticker="CTST",
        market="US",
        sector="반도체",
        bundle_dir=tmp_path / "CTST",
        now=datetime(2026, 12, 22, tzinfo=timezone.utc),
        sec_contact_email="sec@example.com",
    )
    ctx.bundle_dir.mkdir(parents=True)

    items = collect_us_sec(ctx, fetch_json_fn=fake_fetch_json, fetch_text_fn=fake_fetch_text, sleep_fn=lambda _: None)
    by_key = {i.key: i for i in items}

    assert set(by_key) == {"sec_company", "sec_recent_filings", "sec_annual_report", "sec_quarterly_report", "sec_risk_factors"}
    assert by_key["sec_company"].status == "ok"
    assert by_key["sec_annual_report"].status == "ok"
    assert "20-F" in by_key["sec_annual_report"].detail and "FPI" in by_key["sec_annual_report"].detail
    assert by_key["sec_annual_report"].meta.get("is_fpi") is True
    # 작은 문서여도 빈 항목으로 취급하지 않는다
    assert by_key["sec_quarterly_report"].status == "ok"
    assert "6-K" in by_key["sec_quarterly_report"].detail and "정상" in by_key["sec_quarterly_report"].detail
    assert by_key["sec_risk_factors"].status == "ok"
    assert not any(i.status == "empty" for i in items), [i.to_dict() for i in items if i.status == "empty"]

    # 파일이 실제로 저장되었는지
    annual_file = ctx.bundle_dir / by_key["sec_annual_report"].files[0]
    assert annual_file.exists()
    rf_text = (ctx.bundle_dir / "sec/risk_factors.txt").read_text(encoding="utf-8")
    assert "supply chain" in rf_text
    assert "founded in 2001" not in rf_text
    assert ctx.facts["sec"]["is_fpi"] is True
    assert ctx.facts["sec"]["annual_form"] == "20-F"


def test_collect_sec_fpi_without_6k_marks_quarterly_skipped(tmp_path):
    cik = 7654321
    tickers_map = {"1": {"cik_str": cik, "ticker": "FPIX", "title": "Foreign Inc."}}
    subs = _submissions_20f(with_6k=False)

    def fake_fetch_json(url, headers=None, timeout=None, params=None):
        if url == TICKERS_URL:
            return tickers_map
        if url == SUBMISSIONS_URL.format(cik=cik):
            return subs
        raise AssertionError(url)

    def fake_fetch_text(url, headers=None, timeout=None, params=None):
        return FPI_20F_HTML

    ctx = CollectContext(
        ticker="FPIX",
        market="US",
        sector="반도체",
        bundle_dir=tmp_path / "FPIX",
        now=datetime(2026, 12, 22, tzinfo=timezone.utc),
        sec_contact_email="sec@example.com",
    )
    ctx.bundle_dir.mkdir(parents=True)
    items = collect_us_sec(ctx, fetch_json_fn=fake_fetch_json, fetch_text_fn=fake_fetch_text, sleep_fn=lambda _: None)
    by_key = {i.key: i for i in items}
    assert by_key["sec_quarterly_report"].status == "skipped"
    assert "10-Q 없음" in by_key["sec_quarterly_report"].detail


def test_collect_sec_without_contact_email_skips(tmp_path):
    ctx = CollectContext(
        ticker="AAPL",
        market="US",
        sector="반도체",
        bundle_dir=tmp_path / "AAPL",
        now=datetime(2026, 12, 22, tzinfo=timezone.utc),
        sec_contact_email="",
    )
    ctx.bundle_dir.mkdir(parents=True)
    items = collect_us_sec(ctx)
    assert len(items) == 5
    assert all(i.status == "skipped" for i in items)
    assert all("SEC_CONTACT_EMAIL" in i.detail for i in items)
