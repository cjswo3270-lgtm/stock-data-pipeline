"""클로드용 정적 WIKI 생성기 (선택).

`index.json` + 종목별 정적 마크다운/HTML 파일 구조를 만든다.

    wiki/
      index.json
      index.html
      tickers/
        AAPL.md
        AAPL.html

Cloudflare Workers Static Assets 등 정적 호스팅에 그대로 올려 쓸 수 있다.
(배포 방법은 README 의 "WIKI 활용" 절 참고 — 용량이 커지면 R2 로 전환)
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from .utils import write_json, write_text


# ---------------------------------------------------------------------------
# 최소 Markdown -> HTML 변환기 (외부 의존성 없음)
# ---------------------------------------------------------------------------
def _inline_md(text: str) -> str:
    esc = html.escape(text, quote=False)
    esc = re.sub(r"`([^`]+)`", r"<code>\1</code>", esc)
    esc = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", esc)
    esc = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', esc)
    return esc


def markdown_to_html(md: str) -> str:
    lines = (md or "").splitlines()
    out: list[str] = []
    i = 0
    in_code = False
    in_list = False
    table_rows: list[list[str]] = []

    def flush_table() -> None:
        nonlocal table_rows
        if not table_rows:
            return
        out.append("<table>")
        for idx, row in enumerate(table_rows):
            cells = [c.strip() for c in row]
            if idx == 0:
                out.append("<thead><tr>" + "".join(f"<th>{_inline_md(c)}</th>" for c in cells) + "</tr></thead><tbody>")
            else:
                out.append("<tr>" + "".join(f"<td>{_inline_md(c)}</td>" for c in cells) + "</tr>")
        out.append("</tbody></table>")
        table_rows = []

    def close_list() -> None:
        nonlocal in_list
        if in_list:
            out.append("</ul>")
            in_list = False

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if stripped.startswith("```"):
            flush_table()
            close_list()
            if not in_code:
                out.append("<pre><code>")
                in_code = True
            else:
                out.append("</code></pre>")
                in_code = False
            i += 1
            continue
        if in_code:
            out.append(html.escape(line))
            i += 1
            continue

        # table
        if stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2:
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in cells if c):
                i += 1
                continue
            table_rows.append(cells)
            i += 1
            continue
        elif table_rows:
            flush_table()

        if not stripped:
            close_list()
            i += 1
            continue

        m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m:
            close_list()
            level = len(m.group(1))
            out.append(f"<h{level}>{_inline_md(m.group(2))}</h{level}>")
            i += 1
            continue

        if re.fullmatch(r"-{3,}", stripped):
            close_list()
            out.append("<hr>")
            i += 1
            continue

        if stripped.startswith(">"):
            close_list()
            out.append(f"<blockquote>{_inline_md(stripped.lstrip('> ').strip())}</blockquote>")
            i += 1
            continue

        m = re.match(r"^\s*[-*]\s+(.*)$", line)
        if m:
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{_inline_md(m.group(1))}</li>")
            i += 1
            continue

        close_list()
        out.append(f"<p>{_inline_md(stripped)}</p>")
        i += 1

    flush_table()
    close_list()
    if in_code:
        out.append("</code></pre>")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# index.json
# ---------------------------------------------------------------------------
def build_index(
    entries: list[dict[str, Any]],
    *,
    generated_at: str,
    sector: str = "",
    excluded: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """index.json 데이터 구조를 만든다."""
    tickers = sorted(entries, key=lambda e: str(e.get("ticker", "")))
    return {
        "title": "주식자료 WIKI",
        "description": "클로드 등 LLM이 읽기 좋은 정적 주식 분석 위키 인덱스",
        "generated_at": generated_at,
        "sector": sector,
        "count": len(tickers),
        "tickers": tickers,
        "excluded": list(excluded or []),
    }


def _page(title: str, body: str) -> str:
    return f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Apple SD Gothic Neo", sans-serif;
         max-width: 980px; margin: 0 auto; padding: 24px 16px; line-height: 1.55; color: #1f2328; }}
  table {{ border-collapse: collapse; width: 100%; margin: 12px 0; font-size: 0.92rem; }}
  th, td {{ border: 1px solid #d0d7de; padding: 6px 8px; text-align: left; vertical-align: top; }}
  th {{ background: #f6f8fa; }}
  code {{ background: #f6f8fa; padding: 1px 4px; border-radius: 4px; }}
  blockquote {{ border-left: 4px solid #d0d7de; margin: 8px 0; padding: 4px 12px; color: #57606a; }}
  a {{ color: #0969da; }}
  .meta {{ color: #57606a; font-size: 0.9rem; }}
</style>
</head>
<body>
{body}
</body>
</html>
"""


def render_index_html(index: dict[str, Any]) -> str:
    rows = []
    for e in index.get("tickers", []):
        name = html.escape(str(e.get("name") or ""))
        ticker = html.escape(str(e.get("ticker") or ""))
        rows.append(
            f'<tr><td><a href="{html.escape(str(e.get("html") or ""))}"><strong>{ticker}</strong></a></td>'
            f"<td>{name}</td><td>{html.escape(str(e.get('market') or ''))}</td>"
            f"<td>{html.escape(str(e.get('sector') or ''))}</td>"
            f"<td>{html.escape(str(e.get('coverage') or ''))}</td>"
            f"<td>{html.escape(str(e.get('zip_filename') or '-'))}</td>"
            f"<td class=\"meta\">{html.escape(str(e.get('updated_at') or ''))}</td></tr>"
        )
    body = [
        f"<h1>{html.escape(str(index.get('title', '주식자료 WIKI')))}</h1>",
        f"<p class=\"meta\">생성: {html.escape(str(index.get('generated_at', '')))} · 섹터: {html.escape(str(index.get('sector', '')))} · 종목 {index.get('count', 0)}개</p>",
        "<table><thead><tr><th>티커</th><th>이름</th><th>시장</th><th>섹터</th><th>수집 성공/시도</th><th>ZIP</th><th>갱신</th></tr></thead><tbody>",
        *rows,
        "</tbody></table>",
        "<p class=\"meta\">기계가 읽기 좋은 인덱스: <a href=\"index.json\">index.json</a> · 종목별 마크다운: <code>tickers/&lt;TICKER&gt;.md</code></p>",
    ]
    return _page(str(index.get("title", "주식자료 WIKI")), "\n".join(body))


def _front_matter(entry: dict[str, Any]) -> str:
    lines = ["---"]
    for k in ("ticker", "name", "market", "sector", "updated_at", "coverage", "zip_filename", "status"):
        v = entry.get(k)
        if v is not None and v != "":
            lines.append(f"{k}: {str(v).replace(chr(10), ' ')}")
    lines.append("---")
    return "\n".join(lines) + "\n\n"


def build_wiki_site(
    work_dir: Path,
    out_dir: Path,
    *,
    sector: str = "",
    summary: dict[str, Any] | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """work_dir/{TICKER}/ 번들에서 정적 WIKI 사이트를 out_dir 에 만든다."""
    work_dir = Path(work_dir)
    out_dir = Path(out_dir)
    (out_dir / "tickers").mkdir(parents=True, exist_ok=True)
    now = generated_at or datetime.now().astimezone().isoformat(timespec="seconds")

    summary_by_ticker: dict[str, dict[str, Any]] = {}
    if summary:
        for row in summary.get("tickers", []):
            summary_by_ticker[str(row.get("ticker"))] = row

    entries: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []

    if work_dir.is_dir():
        for bundle_dir in sorted(p for p in work_dir.iterdir() if p.is_dir()):
            manifest_path = bundle_dir / "manifest.json"
            if not manifest_path.exists():
                continue
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            ticker = str(manifest.get("ticker") or bundle_dir.name)
            validation = manifest.get("validation") or {}
            srow = summary_by_ticker.get(ticker, {})
            if not validation.get("ok"):
                excluded.append(
                    {
                        "ticker": ticker,
                        "reasons": validation.get("reasons", []),
                    }
                )
                continue
            facts_path = bundle_dir / "facts.json"
            facts: dict[str, Any] = {}
            if facts_path.exists():
                try:
                    facts = json.loads(facts_path.read_text(encoding="utf-8"))
                except Exception:
                    facts = {}
            report_md = ""
            report_path = bundle_dir / "report.md"
            if report_path.exists():
                report_md = report_path.read_text(encoding="utf-8")
            zip_info = srow.get("zip") or {}
            coverage = srow.get("coverage") or ""
            if not coverage:
                items = manifest.get("items") or []
                ok_n = sum(1 for it in items if it.get("status") == "ok")
                tot = sum(1 for it in items if it.get("status") in ("ok", "empty"))
                coverage = f"{ok_n}/{tot}"
            entry = {
                "ticker": ticker,
                "name": facts.get("name") or manifest.get("name") or ticker,
                "market": manifest.get("market", ""),
                "sector": manifest.get("sector", sector),
                "updated_at": manifest.get("generated_at", ""),
                "status": "valid",
                "coverage": coverage,
                "zip_filename": zip_info.get("filename") or "",
                "markdown": f"tickers/{ticker}.md",
                "html": f"tickers/{ticker}.html",
                "tags": [str(manifest.get("market", "")), str(manifest.get("sector", sector))],
                "metrics": {
                    "last_close": (facts.get("price_summary") or {}).get("last_close"),
                    "market_cap": (facts.get("valuation") or {}).get("marketCap")
                    or (facts.get("valuation") or {}).get("marketValue"),
                },
            }
            entries.append(entry)
            write_text(out_dir / entry["markdown"], _front_matter(entry) + report_md)
            html_body = (
                f'<p class="meta"><a href="../index.html">← WIKI 인덱스</a> · '
                f'{html.escape(entry["ticker"])} · {html.escape(entry["market"])} · {html.escape(entry["sector"])} · '
                f'수집 {html.escape(coverage)}</p>\n' + markdown_to_html(report_md)
            )
            write_text(out_dir / entry["html"], _page(f"{ticker} — {entry['name']}", html_body))

    index = build_index(entries, generated_at=now, sector=sector, excluded=excluded)
    write_json(out_dir / "index.json", index)
    write_text(out_dir / "index.html", render_index_html(index))
    return index


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="클로드용 정적 WIKI 사이트 생성")
    parser.add_argument("--work-dir", default="work", help="티커별 번들 디렉토리 (기본 work)")
    parser.add_argument("--out-dir", default="dist/wiki", help="출력 디렉토리 (기본 dist/wiki)")
    parser.add_argument("--sector", default="", help="섹터 이름")
    parser.add_argument("--summary", default="", help="dist/summary.json 경로 (선택)")
    args = parser.parse_args(argv)

    summary = None
    if args.summary:
        try:
            summary = json.loads(Path(args.summary).read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"[warn] summary.json 읽기 실패: {exc}", file=sys.stderr)
    index = build_wiki_site(Path(args.work_dir), Path(args.out_dir), sector=args.sector, summary=summary)
    print(f"[wiki] {args.out_dir}: 종목 {index['count']}개, 제외 {len(index['excluded'])}개")
    for e in index["tickers"]:
        print(f"  - {e['ticker']}: {e['markdown']} · {e['html']}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
