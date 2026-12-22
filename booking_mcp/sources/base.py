"""Interfaccia comune delle fonti dati."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date, datetime

from ..config import PropertyConfig
from ..models import CalendarBlock, Reservation


class DataSource(ABC):
    name: str = "base"

    @abstractmethod
    def get_blocks(self, prop: PropertyConfig, start: date, end: date) -> list[CalendarBlock]:
        """Blocchi occupati che si sovrappongono a [start, end)."""

    @abstractmethod
    def get_reservations(self, prop: PropertyConfig | None = None) -> list[Reservation]:
        """Prenotazioni (tutte o di una struttura)."""

    def last_updated(self, prop: PropertyConfig) -> datetime | None:
        return None


def overlaps(block_start: date, block_end: date, start: date, end: date) -> bool:
    return block_start < end and block_end > start
