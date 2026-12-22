"""수집기 공용 컨텍스트."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import HTTP_TIMEOUT
from ..utils import write_json, write_text


@dataclass
class CollectContext:
    """티커 1개 수집에 필요한 모든 정보."""

    ticker: str
    market: str  # "US" | "KR"
    sector: str
    bundle_dir: Path
    now: datetime
    sec_contact_email: str = ""
    dart_api_key: str = ""
    trade_api_key: str = ""
    fmp_api_key: str = ""
    session: Any = None
    http_timeout: int = HTTP_TIMEOUT
    cache: dict[str, Any] = field(default_factory=dict)
    facts: dict[str, Any] = field(default_factory=dict)

    def rel(self, path: Path) -> str:
        return Path(path).resolve().relative_to(self.bundle_dir.resolve()).as_posix()

    def write_json(self, relpath: str, obj: Any) -> Path:
        return write_json(self.bundle_dir / relpath, obj)

    def write_text(self, relpath: str, text: str) -> Path:
        return write_text(self.bundle_dir / relpath, text)
