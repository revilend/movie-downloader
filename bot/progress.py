from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Job:
    """Bitta yuklash vazifasining holati (status xabarini yangilash uchun)."""

    stage: str = "Navbatda…"
    percent: float | None = None
    detail: str = ""
    cancelled: bool = False

    def update(
        self,
        stage: str | None = None,
        percent: float | None = None,
        detail: str | None = None,
    ) -> None:
        if stage is not None:
            self.stage = stage
        if percent is not None:
            self.percent = percent
        if detail is not None:
            self.detail = detail
