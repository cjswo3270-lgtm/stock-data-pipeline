"""ZIP 패키징, 최소 데이터 검증(껍데기 ZIP 차단), 64MB 초과 경고."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any, Iterable

from .config import (
    DRIVE_DOWNLOAD_LIMIT_BYTES,
    KR_CORE_FINANCIAL_KEYS,
    KR_PRICE_KEY,
    MIN_OK_ITEMS,
    MIN_PRICE_ROWS,
    US_CORE_FINANCIAL_KEYS,
    US_PRICE_KEY,
)
from .models import OK, ValidationResult
from .utils import md5_file


def _as_dict(item: Any) -> dict[str, Any]:
    if isinstance(item, dict):
        return item
    if hasattr(item, "to_dict"):
        return item.to_dict()
    return {
        "key": item.key,
        "label": item.label,
        "source": item.source,
        "status": item.status,
        "detail": item.detail,
        "records": item.records,
        "files": list(item.files),
        "meta": dict(item.meta),
    }


def validate_bundle(items: Iterable[Any], market: str) -> ValidationResult:
    """껍데기 ZIP(상장폐지·오타 티커 등) 차단을 위한 최소 데이터 건수 검증.

    - 가격 이력이 최소 MIN_PRICE_ROWS 행 이상이어야 한다.
    - 성공 항목이 시장별 MIN_OK_ITEMS 개 이상이어야 한다.
    - 핵심 재무(US) / 핵심 재무·시세(KR) 항목 중 최소 1개가 성공이어야 한다.
    """
    market = (market or "US").upper()
    item_dicts = [_as_dict(i) for i in items]
    by_key = {d.get("key"): d for d in item_dicts}
    ok_count = sum(1 for d in item_dicts if d.get("status") == OK)
    counted = sum(1 for d in item_dicts if d.get("status") in (OK, "empty"))
    checks: dict[str, bool] = {}
    reasons: list[str] = []

    price_key = US_PRICE_KEY if market == "US" else KR_PRICE_KEY
    price_item = by_key.get(price_key)
    price_rows = int(price_item.get("records") or 0) if price_item else 0
    price_ok = bool(price_item and price_item.get("status") == OK and price_rows >= MIN_PRICE_ROWS)
    checks[f"{price_key}>={MIN_PRICE_ROWS}rows"] = price_ok
    if not price_ok:
        reasons.append(
            f"가격 이력 부족: {price_key} {price_rows}건 (최소 {MIN_PRICE_ROWS}건 필요)"
        )

    min_ok = MIN_OK_ITEMS.get(market, 4)
    count_ok = ok_count >= min_ok
    checks[f"ok_items>={min_ok}"] = count_ok
    if not count_ok:
        reasons.append(f"수집 항목 부족: 성공 {ok_count}개 (최소 {min_ok}개)")

    core_keys = US_CORE_FINANCIAL_KEYS if market == "US" else KR_CORE_FINANCIAL_KEYS
    core_ok = any(by_key.get(k) and by_key[k].get("status") == OK for k in core_keys)
    checks["core_financial"] = core_ok
    if not core_ok:
        reasons.append("핵심 재무/시세 데이터 없음: " + ", ".join(core_keys))

    return ValidationResult(
        ok=not reasons,
        reasons=reasons,
        checks=checks,
        ok_items=ok_count,
        counted_items=counted,
    )


def build_zip(bundle_dir: Path, zip_path: Path) -> dict[str, Any]:
    """번들 디렉토리의 모든 파일을 ZIP 으로 묶고 크기/MD5/파일 수를 반환한다."""
    bundle_dir = Path(bundle_dir)
    zip_path = Path(zip_path)
    if not bundle_dir.is_dir():
        raise FileNotFoundError(f"번들 디렉토리가 없습니다: {bundle_dir}")
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    files = sorted(
        p
        for p in bundle_dir.rglob("*")
        if p.is_file() and not any(part.startswith(".") for part in p.relative_to(bundle_dir).parts)
    )
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for p in files:
            zf.write(p, arcname=p.relative_to(bundle_dir).as_posix())
    size = zip_path.stat().st_size
    return {
        "path": str(zip_path),
        "filename": zip_path.name,
        "size_bytes": size,
        "md5": md5_file(zip_path),
        "file_count": len(files),
    }


def check_large_file_warning(size_bytes: int, name: str = "") -> str | None:
    """64MB 초과 파일이면 Google Drive API 다운로드 제한 경고 문자열을 돌려준다."""
    if size_bytes is None:
        return None
    if size_bytes <= DRIVE_DOWNLOAD_LIMIT_BYTES:
        return None
    mb = size_bytes / (1024 * 1024)
    return (
        f"⚠️ {name or '파일'} 크기 {mb:.1f}MB > 64MB: Google Drive API 다운로드 제한(64MB)에 걸릴 수 있습니다. "
        "대응 방법 — ① 분할 압축(zip -s 32m archive.zip --out parts.zip 후 조각을 다시 묶기), "
        "② Google Drive 공유 링크로 직접 받기, "
        "③ Google Colab에서 드라이브 마운트(/content/drive/MyDrive/...) 후 읽기."
    )
