"""Fonte ICAL: feed .ics esportati dall'Extranet Booking.com.

Extranet → Tariffe e disponibilità → Sincronizza calendari → Esporta calendario.
Ogni evento di Booking ha DTSTART = check-in e DTEND = check-out (esclusivo),
SUMMARY tipicamente "CLOSED - Not available". Sono supportati anche percorsi
locali a file .ics (utile per test o per feed salvati a mano).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from icalendar import Calendar

from ..config import PropertyConfig, Settings
from ..models import CalendarBlock
from .base import DataSource, overlaps

log = logging.getLogger(__name__)


def mask_url(url: str) -> str:
    """Nasconde il token segreto del feed iCal (chi ha l'URL vede il calendario)."""
    if not url.lower().startswith(("http://", "https://")):
        return url
    parts = urlsplit(url)
    if not parts.query:
        return f"{parts.scheme}://{parts.netloc}{parts.path}"
    tail = parts.query[-4:]
    return f"{parts.scheme}://{parts.netloc}{parts.path}?…{tail}"


def _to_date(value) -> date:
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc)
        return value.date()
    return value


@dataclass
class FeedState:
    url: str
    fetched_at: datetime | None = None
    fetched_monotonic: float = 0.0
    blocks: list[CalendarBlock] = field(default_factory=list)
    error: str | None = None


def parse_ics(content: bytes | str, source_label: str = "ical") -> list[CalendarBlock]:
    cal = Calendar.from_ical(content)
    blocks: list[CalendarBlock] = []
    for ev in cal.walk("VEVENT"):
        if str(ev.get("STATUS", "")).upper() == "CANCELLED":
            continue
        dtstart = ev.get("DTSTART")
        if dtstart is None:
            continue
        start = _to_date(dtstart.dt)
        dtend = ev.get("DTEND")
        end = _to_date(dtend.dt) if dtend is not None else start + timedelta(days=1)
        if end <= start:
            end = start + timedelta(days=1)
        blocks.append(
            CalendarBlock(
                start=start,
                end=end,
                summary=str(ev.get("SUMMARY", "")).strip(),
                uid=str(ev.get("UID")) if ev.get("UID") else None,
                source=source_label,
            )
        )
    blocks.sort(key=lambda b: (b.start, b.end))
    return blocks


class ICalSource(DataSource):
    name = "ical"

    def __init__(self, settings: Settings):
        self.settings = settings
        self._feeds: dict[str, FeedState] = {}

    def _fetch(self, url: str) -> FeedState:
        state = self._feeds.setdefault(url, FeedState(url=url))
        ttl = self.settings.ical_cache_minutes * 60
        if state.fetched_at and (time.monotonic() - state.fetched_monotonic) < ttl:
            return state
        try:
            if url.lower().startswith(("http://", "https://")):
                resp = httpx.get(
                    url,
                    timeout=self.settings.ical_timeout_seconds,
                    follow_redirects=True,
                    headers={"User-Agent": "booking-host-mcp/1.0 (ical-reader)"},
                )
                resp.raise_for_status()
                content: bytes = resp.content
            else:
                path = Path(url.removeprefix("file://")).expanduser()
                content = path.read_bytes()
            state.blocks = parse_ics(content, source_label="ical")
            state.error = None
            state.fetched_at = datetime.now()
            state.fetched_monotonic = time.monotonic()
        except Exception as exc:  # rete, parsing, file mancante
            state.error = f"{type(exc).__name__}: {exc}"
            log.warning("Feed iCal non leggibile %s: %s", mask_url(url), state.error)
            # manteniamo eventuali dati precedenti (stale) invece di svuotare
        return state

    def get_blocks(self, prop: PropertyConfig, start: date, end: date) -> list[CalendarBlock]:
        blocks: list[CalendarBlock] = []
        for url in prop.ical_urls:
            st = self._fetch(url)
            blocks.extend(b for b in st.blocks if overlaps(b.start, b.end, start, end))
        return sorted(blocks, key=lambda b: (b.start, b.end))

    def get_reservations(self, prop=None):
        return []  # iCal Booking non contiene dati ospite/importi

    def feed_status(self, prop: PropertyConfig) -> list[dict]:
        out = []
        for url in prop.ical_urls:
            st = self._fetch(url)
            out.append(
                {
                    "url": mask_url(url),
                    "ok": st.error is None,
                    "events": len(st.blocks),
                    "fetched_at": st.fetched_at.isoformat(timespec="seconds") if st.fetched_at else None,
                    "error": st.error,
                }
            )
        return out

    def last_updated(self, prop: PropertyConfig) -> datetime | None:
        times = [self._fetch(u).fetched_at for u in prop.ical_urls]
        times = [t for t in times if t]
        return max(times) if times else None
