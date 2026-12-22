"""파이프라인 진입점: 티커 입력 → 수집 → 검증 → ZIP 생성 → 요약 로그."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import VERSION
from .collectors.base import CollectContext
from .collectors.kr_dart import collect_kr_dart
from .collectors.kr_price import collect_kr_price
from .collectors.kr_trade import collect_kr_trade
from .collectors.us_fmp import collect_us_fmp
from .collectors.us_sec import collect_us_sec
from .collectors.us_yfinance import collect_us_yfinance
from .config import SECTORS, zip_filename
from .models import ItemResult
from .packaging import build_zip, check_large_file_warning, validate_bundle
from .report import render_report
from .summary import append_step_summary, build_summary, render_summary_markdown
from .tickers import is_valid_ticker, parse_tickers, resolve_market
from .utils import write_json, write_text

def _now_kst() -> datetime:
    try:
        return datetime.now(ZoneInfo("Asia/Seoul"))
    except Exception:  # pragma: no cover
        return datetime.now(timezone(timedelta(hours=9)))


def collect_for_market(ctx: CollectContext) -> list[ItemResult]:
    if ctx.market == "US":
        items: list[ItemResult] = []
        items.extend(collect_us_yfinance(ctx))
        items.extend(collect_us_sec(ctx))
        items.extend(collect_us_fmp(ctx))
        return items
    items = []
    items.extend(collect_kr_dart(ctx))
    items.extend(collect_kr_price(ctx))
    items.extend(collect_kr_trade(ctx))
    return items


def run_pipeline(args: argparse.Namespace) -> dict[str, Any]:
    now = _now_kst()
    now_iso = now.isoformat(timespec="seconds")
    tickers = parse_tickers(args.tickers)

    invalid_inputs: list[dict[str, str]] = []
    valid_tickers: list[str] = []
    for t in tickers:
        if is_valid_ticker(t):
            valid_tickers.append(t)
        else:
            invalid_inputs.append({"ticker": t, "reason": "티커 형식이 올바르지 않습니다 (미국: 영문·숫자·.- 최대 10자, 한국: 6자리 숫자)"})

    work_dir = Path(args.work_dir)
    dist_dir = Path(args.dist_dir)
    zips_dir = dist_dir / "zips"
    work_dir.mkdir(parents=True, exist_ok=True)
    zips_dir.mkdir(parents=True, exist_ok=True)

    env = os.environ
    records: list[dict[str, Any]] = []

    for ticker in valid_tickers:
        market = resolve_market(ticker, args.market)
        bundle_dir = work_dir / ticker
        if bundle_dir.exists():
            shutil.rmtree(bundle_dir)
        bundle_dir.mkdir(parents=True, exist_ok=True)

        ctx = CollectContext(
            ticker=ticker,
            market=market,
            sector=args.sector,
            bundle_dir=bundle_dir,
            now=now,
            sec_contact_email=env.get("SEC_CONTACT_EMAIL", ""),
            dart_api_key=env.get("DART_API_KEY", ""),
            trade_api_key=env.get("TRADE_API_KEY", ""),
            fmp_api_key=env.get("FMP_API_KEY", ""),
        )
        print(f"[{ticker}] 수집 시작 ({market} / {args.sector})")
        try:
            items = collect_for_market(ctx)
        except Exception as exc:  # 수집기 내부 버그로 전체 배치가 죽지 않도록 방어
            items = [
                ItemResult(
                    "collector_error",
                    "수집기 예외",
                    "pipeline",
                    "empty",
                    detail=f"{exc.__class__.__name__}: {exc}",
                )
            ]

        validation = validate_bundle(items, market)
        facts = ctx.facts or {}
        name = str(facts.get("name") or ticker)
        manifest = {
            "ticker": ticker,
            "name": name,
            "market": market,
            "sector": args.sector,
            "generated_at": now_iso,
            "pipeline_version": VERSION,
            "validation": validation.to_dict(),
            "items": [it.to_dict() for it in items],
        }
        write_json(bundle_dir / "facts.json", facts)
        write_json(bundle_dir / "manifest.json", manifest)
        report_md = render_report(manifest, items, validation.to_dict(), facts)
        write_text(bundle_dir / "report.md", report_md)

        ok_n = sum(1 for i in items if i.status == "ok")
        tot_n = sum(1 for i in items if i.counted)
        warnings: list[str] = []
        zip_meta: dict[str, Any] | None = None
        excluded_reason = ""

        if validation.ok:
            zip_path = zips_dir / zip_filename(ticker, now)
            zip_info = build_zip(bundle_dir, zip_path)
            zip_meta = {
                "filename": zip_info["filename"],
                "size_bytes": zip_info["size_bytes"],
                "md5": zip_info["md5"],
                "file_count": zip_info["file_count"],
            }
            warn = check_large_file_warning(zip_info["size_bytes"], zip_info["filename"])
            if warn:
                warnings.append(warn)
                print(warn)
            print(
                f"[{ticker}] 수집 {ok_n}/{tot_n} · 검증 통과 · ZIP {zip_info['filename']} "
                f"({zip_info['size_bytes'] / 1024:.1f}KB, 파일 {zip_info['file_count']}개, md5 {zip_info['md5']})"
            )
        else:
            excluded_reason = "; ".join(validation.reasons)
            print(f"[{ticker}] 수집 {ok_n}/{tot_n} · ⛔ 검증 제외 — {excluded_reason}")

        records.append(
            {
                "ticker": ticker,
                "name": name,
                "market": market,
                "sector": args.sector,
                "items": [it.to_dict() for it in items],
                "validation": validation.to_dict(),
                "zip": zip_meta,
                "warnings": warnings,
                "excluded_reason": excluded_reason,
            }
        )

    run_id = args.run_id or env.get("GITHUB_RUN_ID", "")
    summary = build_summary(
        records,
        generated_at=now_iso,
        sector=args.sector,
        run_id=run_id,
        invalid_inputs=invalid_inputs,
    )
    write_json(dist_dir / "summary.json", summary)
    markdown = render_summary_markdown(summary)
    write_text(dist_dir / "summary.md", markdown)
    print("\n" + markdown)
    append_step_summary(markdown, None)
    return summary


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="주식 자료 파이프라인 (무료 데이터 소스)")
    p.add_argument("--tickers", required=True, help="쉼표 구분 티커. 예: AAPL,MSFT,NVDA 또는 005930,000660")
    p.add_argument("--sector", required=True, choices=SECTORS, help="Google Drive 섹터 폴더")
    p.add_argument("--market", default="auto", choices=["auto", "US", "KR"], help="시장 (auto: 자동 판별)")
    p.add_argument("--work-dir", default="work", help="티커별 번들 디렉토리 (기본 work)")
    p.add_argument("--dist-dir", default="dist", help="ZIP·요약 출력 디렉토리 (기본 dist)")
    p.add_argument("--run-id", default="", help="실행 식별자 (기본: GITHUB_RUN_ID)")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not parse_tickers(args.tickers):
        parser.error("--tickers 에 최소 1개 티커를 입력하세요")
    run_pipeline(args)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
