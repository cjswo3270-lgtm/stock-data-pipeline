import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.wiki_builder import build_index, build_wiki_site, markdown_to_html  # noqa: E402


def _write_bundle(work: Path, ticker: str, *, valid: bool = True, name: str = "Test Corp"):
    b = work / ticker
    b.mkdir(parents=True)
    manifest = {
        "ticker": ticker,
        "name": name,
        "market": "US" if ticker.isalpha() else "KR",
        "sector": "반도체",
        "generated_at": "2026-12-22T17:00:00+09:00",
        "validation": {"ok": valid, "reasons": [] if valid else ["가격 이력 부족"]},
        "items": [
            {"key": "a", "status": "ok"},
            {"key": "b", "status": "empty"},
        ],
    }
    (b / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    (b / "facts.json").write_text(
        json.dumps(
            {"name": name, "price_summary": {"last_close": 123.4}, "valuation": {"marketCap": 999}},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (b / "report.md").write_text(f"# {ticker} — {name}\n\n## 1. 수집 요약\n\n**1/2 (50.0%)**\n", encoding="utf-8")


def test_build_index_structure_and_count():
    entries = [
        {"ticker": "MSFT", "name": "Microsoft", "market": "US", "sector": "반도체", "markdown": "tickers/MSFT.md", "html": "tickers/MSFT.html"},
        {"ticker": "AAPL", "name": "Apple", "market": "US", "sector": "반도체", "markdown": "tickers/AAPL.md", "html": "tickers/AAPL.html"},
    ]
    idx = build_index(entries, generated_at="2026-12-22T17:00:00+09:00", sector="반도체")
    assert idx["count"] == 2
    assert [e["ticker"] for e in idx["tickers"]] == ["AAPL", "MSFT"]  # 정렬
    assert idx["sector"] == "반도체" and idx["generated_at"].startswith("2026-12-22")
    assert idx["excluded"] == []


def test_build_wiki_site_writes_index_json_and_ticker_pages(tmp_path):
    work = tmp_path / "work"
    out = tmp_path / "wiki"
    _write_bundle(work, "AAPL", valid=True, name="Apple Inc.")
    _write_bundle(work, "005930", valid=True, name="삼성전자")
    _write_bundle(work, "BADTICK", valid=False, name="Delisted Inc.")

    summary = {
        "tickers": [
            {"ticker": "AAPL", "coverage": "11/12 (91.7%)", "zip": {"filename": "AAPL_20261222-1700.zip"}},
            {"ticker": "005930", "coverage": "7/8 (87.5%)", "zip": {"filename": "005930_20261222-1700.zip"}},
            {"ticker": "BADTICK", "coverage": "1/5 (20.0%)", "zip": None},
        ]
    }
    index = build_wiki_site(work, out, sector="반도체", summary=summary, generated_at="2026-12-22T17:00:00+09:00")

    index_path = out / "index.json"
    assert index_path.exists()
    loaded = json.loads(index_path.read_text(encoding="utf-8"))
    assert loaded["count"] == 2
    assert [t["ticker"] for t in loaded["tickers"]] == ["005930", "AAPL"]
    aapl = [t for t in loaded["tickers"] if t["ticker"] == "AAPL"][0]
    assert aapl["name"] == "Apple Inc."
    assert aapl["markdown"] == "tickers/AAPL.md"
    assert aapl["html"] == "tickers/AAPL.html"
    assert aapl["coverage"] == "11/12 (91.7%)"
    assert aapl["zip_filename"] == "AAPL_20261222-1700.zip"
    assert aapl["metrics"]["last_close"] == 123.4
    assert aapl["metrics"]["market_cap"] == 999
    # 검증 제외 티커는 별도 목록으로
    assert [e["ticker"] for e in loaded["excluded"]] == ["BADTICK"]
    assert not (out / "tickers" / "BADTICK.md").exists()

    md = (out / "tickers" / "AAPL.md").read_text(encoding="utf-8")
    assert md.startswith("---\n") and "ticker: AAPL" in md and "# AAPL — Apple Inc." in md
    html = (out / "tickers" / "AAPL.html").read_text(encoding="utf-8")
    assert "<h1>AAPL — Apple Inc.</h1>" in html
    index_html = (out / "index.html").read_text(encoding="utf-8")
    assert "tickers/AAPL.html" in index_html and "AAPL" in index_html
    assert index == loaded


def test_markdown_to_html_basic():
    md = "# 제목\n\n| A | B |\n| --- | --- |\n| 1 | **2** |\n\n- 하나\n- 둘\n\n`code` [link](https://example.com)"
    html = markdown_to_html(md)
    assert "<h1>제목</h1>" in html
    assert "<table>" in html and "<th>A</th>" in html and "<td><strong>2</strong></td>" in html
    assert "<li>하나</li>" in html
    assert "<code>code</code>" in html
    assert '<a href="https://example.com">link</a>' in html
