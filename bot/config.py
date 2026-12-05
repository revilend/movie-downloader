"""Muhit o'zgaruvchilaridan o'qiladigan konfiguratsiya."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _str(name: str) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or None


def _int(name: str, default: int) -> int:
    raw = _str(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise SystemExit(f"{name} butun son bo'lishi kerak, hozir: {raw!r}") from exc


def _bool(name: str, default: bool) -> bool:
    raw = _str(name)
    if raw is None:
        return default
    return raw.lower() in {"1", "true", "yes", "on", "ha", "da"}


def _opt_int(name: str) -> int | None:
    raw = _str(name)
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _ids(name: str) -> tuple[int, ...]:
    raw = _str(name)
    if raw is None:
        return ()
    ids: list[int] = []
    for part in raw.replace(" ", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if not part.lstrip("-").isdigit():
            raise SystemExit(f"{name} ichida noto'g'ri Telegram ID: {part!r}")
        ids.append(int(part))
    return tuple(ids)


@dataclass(frozen=True)
class Config:
    token: str
    api_base: str | None
    work_dir: Path
    max_concurrent: int
    max_seconds: int
    max_upload_mb: int
    sniff_seconds: int
    record_fallback: bool
    allowed_users: tuple[int, ...]
    ttl_minutes: int
    split_large_files: bool
    health_port: int | None
    job_timeout_s: int

    @classmethod
    def from_env(cls) -> "Config":
        token = _str("BOT_TOKEN")
        if not token:
            raise SystemExit(
                "BOT_TOKEN topilmadi. `.env.example` dan `.env` yaratib, tokenni yozing."
            )
        return cls(
            token=token,
            api_base=_str("TELEGRAM_API_BASE"),
            work_dir=Path(_str("WORK_DIR") or "data/jobs"),
            max_concurrent=max(1, _int("MAX_CONCURRENT", 1)),
            max_seconds=max(10, _int("MAX_VIDEO_SECONDS", 14400)),
            max_upload_mb=max(1, _int("MAX_UPLOAD_MB", 50)),
            sniff_seconds=max(10, _int("SNIFF_SECONDS", 35)),
            record_fallback=_bool("ALLOW_RECORD_FALLBACK", True),
            allowed_users=_ids("ALLOWED_USERS"),
            ttl_minutes=max(5, _int("FILE_TTL_MINUTES", 120)),
            split_large_files=_bool("SPLIT_LARGE_FILES", True),
            health_port=_opt_int("PORT"),
            job_timeout_s=max(60, _int("JOB_TIMEOUT_MINUTES", 180) * 60),
        )
