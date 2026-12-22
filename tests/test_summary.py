import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.models import ItemResult  # noqa: E402
from src.summary import build_summary, ratio_text, render_summary_markdown, summarize_items  # noqa: E402


def test_ratio_text_format():
    assert ratio_text(66, 78) == "66/78 (84.6%)"
    assert ratio_text(0, 0) == "0/0 (0.0%)"


def test_summarize_counts_skips_excluded_from_denominator():
    items = [
        ItemResult("a", "A", "s", "ok"),
        ItemResult("b", "B", "s", "ok"),
        ItemResult("c", "C", "s", "empty", detail="HTTP 403"),
        ItemResult("d", "D", "s", "skipped", detail="FMP_API_KEY 미설정"),
    ]
    s = summarize_items(items)
    assert (s["ok"], s["empty"], s["skipped"], s["total"]) == (2, 1, 1, 3)
    assert s["ratio"] == "2/3 (66.7%)"


def _items(ok_n, empty_n, skipped_n=0):
    items = []
    for i in range(ok_n):
        items.append(ItemResult(f"ok_{i}", f"성공항목 {i}", "yfinance", "ok", records=10))
    for i in range(empty_n):
        items.append(ItemResult(f"empty_{i}", f"빈항목 {i}", "SEC EDGAR", "empty", detail=f"타임아웃 사유 {i}"))
    for i in range(skipped_n):
        items.append(ItemResult(f"skipped_{i}", f"건너뜀 {i}", "FMP", "skipped", detail="키 미설정"))
    return [i.to_dict() for i in items]


def test_build_summary_total_ratio_66_over_78_and_markdown():
    records = [
        {
            "ticker": "AAPL",
            "name": "Apple Inc.",
            "market": "US",
            "sector": "반도체",
            "items": _items(40, 8, 2),
            "validation": {"ok": True, "reasons": [], "checks": {}, "ok_items": 40, "counted_items": 48},
            "zip": {"filename": "AAPL_20261222-1700.zip", "size_bytes": 2048, "md5": "abc", "file_count": 10},
            "warnings": ["⚠️ 큰 파일 경고 예시"],
            "excluded_reason": "",
        },
        {
            "ticker": "MSFT",
            "name": "Microsoft",
            "market": "US",
            "sector": "반도체",
            "items": _items(26, 4, 1),
            "validation": {"ok": False, "reasons": ["가격 이력 부족: yf_price_history 5건 (최소 20건 필요)"], "checks": {}, "ok_items": 26, "counted_items": 30},
            "zip": None,
            "warnings": [],
            "excluded_reason": "가격 이력 부족: yf_price_history 5건 (최소 20건 필요)",
        },
    ]
    summary = build_summary(records, generated_at="2026-12-22T17:00:00+09:00", sector="반도체", invalid_inputs=[{"ticker": "!!!", "reason": "형식 오류"}])

    assert summary["totals"]["ok"] == 66
    assert summary["totals"]["total"] == 78
    assert summary["totals"]["skipped"] == 3
    assert summary["totals"]["ratio"].startswith("66/78")
    assert summary["valid_count"] == 1 and summary["excluded_count"] == 1

    md = render_summary_markdown(summary)
    assert "66/78 (84.6%)" in md
    assert "AAPL_20261222-1700.zip" in md
    assert "빈항목 0" in md and "타임아웃 사유 0" in md
    assert "가격 이력 부족" in md
    assert "⚠️ 큰 파일 경고 예시" in md
    assert "형식 오류" in md
    assert "```" not in md  # 마크다운 표 형태 유지
