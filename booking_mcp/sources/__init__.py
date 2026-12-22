"""BookingDataSource: astrazione unica sopra ICAL + CSV_EXPORT + MOCK.

Regole di selezione (DATA_SOURCE nel .env):
- mock  → sempre dati fittizi.
- real  → solo iCal + CSV (anche se vuoti).
- auto  → real se esiste almeno un URL iCal o un file in data/exports/, altrimenti mock.

Per la disponibilità: iCal è la fonte di verità (in tempo reale); se una struttura
non ha feed iCal si ricade sulle prenotazioni confermate dei CSV.
Per prenotazioni/incassi: CSV (iCal Booking non contiene nomi né importi).
"""

from __future__ import annotations

from datetime import date, datetime

from ..config import PropertyConfig, Settings, load_settings
from ..models import CalendarBlock, Reservation
from .csv_source import CSVSource
from .ical_source import ICalSource, mask_url
from .mock_source import DEMO_PROPERTIES, MockSource

__all__ = ["BookingDataSource", "mask_url"]


class BookingDataSource:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or load_settings()
        s = self.settings
        configured = list(s.properties)
        self.ical = ICalSource(s)
        # per il CSV servono le strutture: se non configurate ne creiamo una di default
        csv_props = configured or [PropertyConfig(id="struttura", name="La mia struttura")]
        self.csv = CSVSource(s, csv_props)

        has_ical = any(p.ical_urls for p in configured)
        has_csv = self.csv.has_data()
        if s.data_source == "mock":
            self.mode, self.reason = "mock", "DATA_SOURCE=mock nel .env"
        elif s.data_source == "real":
            self.mode, self.reason = "real", "DATA_SOURCE=real nel .env"
        elif has_ical or has_csv:
            found = [x for x, ok in (("feed iCal", has_ical), ("file CSV/XLSX", has_csv)) if ok]
            self.mode, self.reason = "real", "Trovati " + " e ".join(found)
        else:
            self.mode, self.reason = "mock", (
                "Nessun URL iCal nel .env e nessun file in data/exports/: uso dati DEMO"
            )

        if self.mode == "mock":
            self.properties = configured or DEMO_PROPERTIES
            self.mock = MockSource(self.properties)
        else:
            self.properties = csv_props
            self.mock = None

    # ------------------------------------------------------------------ helpers
    def get_property(self, property_id: str | None) -> PropertyConfig:
        if property_id is None:
            if len(self.properties) == 1:
                return self.properties[0]
            raise ValueError(
                "Più strutture configurate: specifica property_id tra "
                + ", ".join(p.id for p in self.properties)
            )
        pid = property_id.strip().lower()
        for p in self.properties:
            if p.id == pid or p.name.lower() == pid:
                return p
        matches = [p for p in self.properties if pid in p.name.lower() or pid in p.id]
        if len(matches) == 1:
            return matches[0]
        raise ValueError(
            f"Struttura '{property_id}' non trovata. Disponibili: "
            + ", ".join(f"{p.id} ({p.name})" for p in self.properties)
        )

    def availability_source(self, prop: PropertyConfig) -> str:
        if self.mode == "mock":
            return "mock"
        return "ical" if prop.ical_urls else "csv"

    def get_blocks(self, prop: PropertyConfig, start: date, end: date) -> list[CalendarBlock]:
        src = self.availability_source(prop)
        if src == "mock":
            return self.mock.get_blocks(prop, start, end)
        if src == "ical":
            return self.ical.get_blocks(prop, start, end)
        return self.csv.get_blocks(prop, start, end)

    def get_reservations(self, prop: PropertyConfig | None = None) -> list[Reservation]:
        if self.mode == "mock":
            return self.mock.get_reservations(prop)
        return self.csv.get_reservations(prop)

    def last_updated(self, prop: PropertyConfig) -> datetime | None:
        if self.mode == "mock":
            return self.mock.last_updated(prop)
        times = [t for t in (self.ical.last_updated(prop) if prop.ical_urls else None,
                             self.csv.last_updated(prop)) if t]
        return max(times) if times else None

    def warnings(self) -> list[str]:
        return [] if self.mode == "mock" else list(self.csv.warnings)
