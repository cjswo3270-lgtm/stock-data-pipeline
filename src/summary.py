"""수집 성공/빈 항목 비율 요약 (JSON + Markdown / GitHub Step Summary)."""

from __future__ import annotations

from typing import Any, Iterable

from .models import EMPTY, OK, SKIPPED, ItemResult


def _status_of(item: Any) -> str:
    if isinstance(item, dict):
        return str(item.get("status", ""))
    return str(getattr(item, "status", ""))


def _get(item: Any, key: str, default: Any = "") -> Any:
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


def ratio_text(ok: int, total: int) -> str:
    """예: 66/78 (84.6%)"""
    pct = (ok / total * 100.0) if total else 0.0
    return f"{ok}/{total} ({pct:.1f}%)"


def summarize_items(items: Iterable[Any]) -> dict[str, Any]:
    items = list(items)
    ok = sum(1 for i in items if _status_of(i) == OK)
    empty = sum(1 for i in items if _status_of(i) == EMPTY)
    skipped = sum(1 for i in items if _status_of(i) == SKIPPED)
    total = ok + empty
    return {
        "items": len(items),
        "total": total,
        "ok": ok,
        "empty": empty,
        "skipped": skipped,
        "ratio": ratio_text(ok, total),
        "ratio_value": round((ok / total), 4) if total else 0.0,
    }


def build_summary(
    records: list[dict[str, Any]],
    *,
    generated_at: str,
    sector: str,
    run_id: str = "",
    invalid_inputs: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """티커별 기록(record) 목록에서 전체 요약 JSON 을 만든다.

    record 필드: ticker, market, name, sector, items(list), validation(dict),
    zip(dict|None), warnings(list[str]), excluded_reason(str)
    """
    ticker_rows: list[dict[str, Any]] = []
    all_items: list[Any] = []
    for rec in records:
        items = list(rec.get("items") or [])
        all_items.extend(items)
        s = summarize_items(items)
        failed = [
            {
                "key": _get(i, "key"),
                "label": _get(i, "label"),
                "source": _get(i, "source"),
                "detail": _get(i, "detail"),
            }
            for i in items
            if _status_of(i) == EMPTY
        ]
        skipped_items = [
            {
                "key": _get(i, "key"),
                "label": _get(i, "label"),
                "detail": _get(i, "detail"),
            }
            for i in items
            if _status_of(i) == SKIPPED
        ]
        validation = rec.get("validation") or {}
        ticker_rows.append(
            {
                "ticker": rec.get("ticker"),
                "name": rec.get("name", ""),
                "market": rec.get("market"),
                "sector": rec.get("sector", sector),
                "status": "valid" if validation.get("ok") else "excluded",
                "coverage": s["ratio"],
                "ok": s["ok"],
                "total": s["total"],
                "empty": s["empty"],
                "skipped": s["skipped"],
                "validation": validation,
                "failed_items": failed,
                "skipped_items": skipped_items,
                "zip": rec.get("zip"),
                "warnings": list(rec.get("warnings") or []),
                "excluded_reason": rec.get("excluded_reason", ""),
            }
        )

    totals = summarize_items(all_items)
    valid = [r for r in ticker_rows if r["status"] == "valid"]
    excluded = [r for r in ticker_rows if r["status"] != "valid"]
    return {
        "title": "주식 데이터 파이프라인 실행 요약",
        "generated_at": generated_at,
        "run_id": run_id,
        "sector": sector,
        "totals": totals,
        "tickers": ticker_rows,
        "valid_count": len(valid),
        "excluded_count": len(excluded),
        "invalid_inputs": list(invalid_inputs or []),
    }


def _fmt_bytes(n: int | None) -> str:
    if n is None:
        return "-"
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.1f}MB"
    if n >= 1024:
        return f"{n / 1024:.1f}KB"
    return f"{n}B"


def render_summary_markdown(summary: dict[str, Any]) -> str:
    """GitHub Step Summary / summary.md 용 Markdown."""
    lines: list[str] = []
    t = summary.get("totals", {})
    lines.append("## 📈 주식 데이터 파이프라인 실행 요약")
    lines.append("")
    lines.append(f"- 생성 시각: `{summary.get('generated_at', '')}`")
    lines.append(f"- 섹터 폴더: **{summary.get('sector', '')}**")
    if summary.get("run_id"):
        lines.append(f"- Run ID: `{summary.get('run_id')}`")
    lines.append(
        f"- **수집 성공/빈 항목 비율: {t.get('ratio', '0/0 (0.0%)')}** "
        f"(성공 {t.get('ok', 0)} · 빈 항목 {t.get('empty', 0)} · 건너뜀 {t.get('skipped', 0)})"
    )
    lines.append(f"- ZIP 생성(업로드 대상): **{summary.get('valid_count', 0)}개** · 검증 제외: **{summary.get('excluded_count', 0)}개**")
    lines.append("")
    lines.append("| 티커 | 시장 | 이름 | 수집 성공/시도 | 검증 | ZIP | 크기 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for row in summary.get("tickers", []):
        z = row.get("zip") or {}
        status = "✅ 통과" if row.get("status") == "valid" else "⛔ 제외"
        zip_name = z.get("filename") or "-"
        lines.append(
            f"| `{row.get('ticker')}` | {row.get('market')} | {_md_escape(row.get('name') or '')} | "
            f"{row.get('coverage')} | {status} | {zip_name} | {_fmt_bytes(z.get('size_bytes'))} |"
        )
    lines.append("")

    invalid_inputs = summary.get("invalid_inputs") or []
    if invalid_inputs:
        lines.append("### ⚠️ 입력 오류로 제외된 티커")
        for inv in invalid_inputs:
            lines.append(f"- `{inv.get('ticker')}`: {inv.get('reason')}")
        lines.append("")

    excluded = [r for r in summary.get("tickers", []) if r.get("status") != "valid"]
    if excluded:
        lines.append("### ⛔ 최소 데이터 검증 미달 (Drive 업로드·ZIP 생성 제외)")
        for row in excluded:
            reasons = (row.get("validation") or {}).get("reasons") or [row.get("excluded_reason") or "사유 없음"]
            lines.append(f"- `{row.get('ticker')}` ({row.get('market')}): " + "; ".join(str(x) for x in reasons))
            lines.append("  - 상장폐지·오타 티커이거나 일시적인 데이터 소스 장애일 수 있습니다. 티커를 확인한 뒤 다시 실행해 주세요.")
        lines.append("")

    failed_rows = [r for r in summary.get("tickers", []) if r.get("failed_items")]
    if failed_rows:
        lines.append("### 🔍 빈 항목 (403·타임아웃·데이터 없음)")
        lines.append("")
        lines.append("| 티커 | 항목 key | 항목 | 출처 | 사유 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for row in failed_rows:
            for f in row["failed_items"]:
                lines.append(
                    f"| `{row.get('ticker')}` | `{f.get('key')}` | {_md_escape(str(f.get('label') or ''))} | "
                    f"{_md_escape(str(f.get('source') or ''))} | {_md_escape(str(f.get('detail') or ''))} |"
                )
        lines.append("")

    skipped_rows = [r for r in summary.get("tickers", []) if r.get("skipped_items")]
    if skipped_rows:
        lines.append("### ⏭️ 건너뜀 (선택 항목·키 미설정·해당 없음)")
        lines.append("")
        lines.append("| 티커 | 항목 key | 사유 |")
        lines.append("| --- | --- | --- |")
        for row in skipped_rows:
            for s in row["skipped_items"]:
                lines.append(f"| `{row.get('ticker')}` | `{s.get('key')}` | {_md_escape(str(s.get('detail') or ''))} |")
        lines.append("")

    warnings = [(r.get("ticker"), w) for r in summary.get("tickers", []) for w in (r.get("warnings") or [])]
    if warnings:
        lines.append("### ⚠️ 경고")
        for ticker, w in warnings:
            lines.append(f"- `{ticker}`: {w}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _md_escape(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ").strip()


def append_step_summary(markdown: str, step_summary_path: str | None) -> None:
    """GITHUB_STEP_SUMMARY 환경변수 경로가 있으면 덧붙인다."""
    import os

    path = step_summary_path or os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(markdown)
            if not markdown.endswith("\n"):
                fh.write("\n")
            fh.write("\n")
    except Exception:  # pragma: no cover - 요약 기록 실패가 파이프라인을 죽이면 안 됨
        pass
