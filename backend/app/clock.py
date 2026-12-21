"""UTC/local timezone-aware ISO-8601 clock helper."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta


def parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


class Clock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    def now_iso(self) -> str:
        return self.now().isoformat(timespec="seconds")

    def after_seconds(self, seconds: int) -> str:
        return (self.now() + timedelta(seconds=seconds)).isoformat(timespec="seconds")

    def after_days(self, days: int) -> str:
        return (self.now() + timedelta(days=days)).isoformat(timespec="seconds")
