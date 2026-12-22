"""데이터 모델."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

OK = "ok"
EMPTY = "empty"
SKIPPED = "skipped"
VALID_STATUSES = (OK, EMPTY, SKIPPED)


@dataclass
class ItemResult:
    """수집 항목 1개(예: yfinance 연간 손익계산서, SEC 10-K 원문)의 결과."""

    key: str
    label: str
    source: str
    status: str
    detail: str = ""
    records: int = 0
    files: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.status not in VALID_STATUSES:
            raise ValueError(f"알 수 없는 status: {self.status}")

    @property
    def counted(self) -> bool:
        """성공/빈 항목 비율의 분모에 들어가는지 (건너뜀은 제외)."""
        return self.status in (OK, EMPTY)

    @property
    def ok(self) -> bool:
        return self.status == OK

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ValidationResult:
    """껍데기 ZIP 차단을 위한 최소 데이터 검증 결과."""

    ok: bool
    reasons: list[str] = field(default_factory=list)
    checks: dict[str, bool] = field(default_factory=dict)
    ok_items: int = 0
    counted_items: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
