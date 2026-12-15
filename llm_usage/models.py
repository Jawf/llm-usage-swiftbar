"""Normalized data model shared by all usage providers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional


class ProviderError(Exception):
    """User-facing provider failure (message can be shown in the menu)."""


@dataclass
class QuotaWindow:
    key: str
    label: str
    used: Optional[float] = None
    total: Optional[float] = None
    remaining: Optional[float] = None
    percentage: Optional[float] = None
    unit: str = "credits"
    available: Optional[bool] = None

    @property
    def used_ratio(self) -> Optional[float]:
        if self.total is not None and self.total > 0 and self.used is not None:
            return max(0.0, min(1.0, self.used / self.total))
        if self.percentage is not None and 0.0 <= self.percentage <= 1.0:
            return self.percentage
        return None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "used": self.used,
            "total": self.total,
            "remaining": self.remaining,
            "percentage": self.percentage,
            "unit": self.unit,
            "available": self.available,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "QuotaWindow":
        return cls(
            key=str(data.get("key", "")),
            label=str(data.get("label", "")),
            used=data.get("used"),
            total=data.get("total"),
            remaining=data.get("remaining"),
            percentage=data.get("percentage"),
            unit=str(data.get("unit") or "credits"),
            available=data.get("available"),
        )


@dataclass
class UsageSnapshot:
    provider_id: str
    provider_name: str
    short_name: str
    icon: str
    plan: Optional[str]
    windows: List[QuotaWindow]
    reset_at: Optional[datetime]
    fetched_at: datetime
    plan_code: Optional[str] = None
    source: str = "live"
    detail_url: Optional[str] = None
    notice: Optional[str] = None
    warning: Optional[str] = None
    exhausted: bool = False

    @property
    def primary_window(self) -> Optional[QuotaWindow]:
        return self.windows[0] if self.windows else None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "provider_name": self.provider_name,
            "short_name": self.short_name,
            "icon": self.icon,
            "plan": self.plan,
            "plan_code": self.plan_code,
            "windows": [w.to_dict() for w in self.windows],
            "reset_at": self.reset_at.isoformat() if self.reset_at else None,
            "fetched_at": self.fetched_at.isoformat(),
            "source": self.source,
            "detail_url": self.detail_url,
            "notice": self.notice,
            "warning": self.warning,
            "exhausted": self.exhausted,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "UsageSnapshot":
        reset_at = data.get("reset_at")
        return cls(
            provider_id=str(data["provider_id"]),
            provider_name=str(data["provider_name"]),
            short_name=str(data.get("short_name") or data["provider_name"]),
            icon=str(data.get("icon") or ""),
            plan=data.get("plan"),
            plan_code=data.get("plan_code"),
            windows=[QuotaWindow.from_dict(w) for w in data.get("windows") or []],
            reset_at=datetime.fromisoformat(reset_at) if reset_at else None,
            fetched_at=datetime.fromisoformat(data["fetched_at"]),
            source=str(data.get("source") or "live"),
            detail_url=data.get("detail_url"),
            notice=data.get("notice"),
            warning=data.get("warning"),
            exhausted=bool(data.get("exhausted", False)),
        )


@dataclass
class ProviderResult:
    provider_id: str
    provider_name: str
    short_name: str
    icon: str
    snapshot: Optional[UsageSnapshot]
    error: Optional[str] = None
    hint: Optional[str] = None
    app_name: Optional[str] = None
    usage_url: Optional[str] = None
