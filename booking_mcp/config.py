"""Configurazione da file .env.

Il file .env viene sempre cercato nella cartella del progetto (non nella directory
corrente), perché Claude Desktop avvia il server da una cwd arbitraria.

Schema variabili per struttura (ID in maiuscolo, es. CASA_MARE):
    PROPERTIES=casa_mare,loft_centro
    PROPERTY_CASA_MARE_NAME=Casa Vista Mare
    PROPERTY_CASA_MARE_ICAL_URLS=https://...ics,https://...ics
    PROPERTY_CASA_MARE_CSV_MATCH=Casa Vista Mare
    ...vedi .env.example
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = Path(os.environ.get("BOOKING_MCP_ENV_FILE", PROJECT_ROOT / ".env"))

load_dotenv(ENV_FILE, override=False)


def _get(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    return value.strip()


def _get_float(name: str, default: float | None = None) -> float | None:
    raw = _get(name)
    if raw is None:
        return default
    try:
        return float(raw.replace(",", "."))
    except ValueError:
        return default


def _get_int(name: str, default: int) -> int:
    raw = _get(name)
    try:
        return int(raw) if raw is not None else default
    except ValueError:
        return default


def _resolve_path(raw: str) -> Path:
    p = Path(raw).expanduser()
    return p if p.is_absolute() else (PROJECT_ROOT / p).resolve()


@dataclass
class PropertyConfig:
    id: str
    name: str
    ical_urls: list[str] = field(default_factory=list)
    csv_match: list[str] = field(default_factory=list)
    units: int = 1
    base_price: float | None = None
    min_price: float | None = None
    max_price: float | None = None
    max_guests: int | None = None
    address: str | None = None
    city: str | None = None
    checkin_from: str = "15:00"
    checkin_until: str = "22:00"
    checkout_until: str = "10:00"
    wifi_name: str | None = None
    wifi_password: str | None = None
    host_name: str | None = None
    host_phone: str | None = None
    checkin_instructions: str | None = None
    parking_info: str | None = None
    house_rules: str | None = None
    review_link: str | None = None


@dataclass
class Settings:
    data_source: str  # auto | mock | real
    exports_dir: Path
    ical_cache_minutes: int
    ical_timeout_seconds: float
    currency: str
    default_commission_pct: float
    payment_fee_pct: float
    include_sample_files: bool
    properties: list[PropertyConfig]


def _split(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [p.strip() for p in raw.replace(";", ",").replace("\n", ",").split(",") if p.strip()]


def _is_placeholder(url: str) -> bool:
    u = url.upper()
    return "INCOLLA" in u or "YOUR-TOKEN" in u or u.endswith("T=...")


def _load_property(pid: str) -> PropertyConfig:
    key = f"PROPERTY_{pid.upper()}_"
    g = lambda n, d=None: _get(key + n, d)  # noqa: E731
    return PropertyConfig(
        id=pid.lower(),
        name=g("NAME", pid.replace("_", " ").title()),
        ical_urls=[u for u in _split(g("ICAL_URLS") or g("ICAL_URL")) if not _is_placeholder(u)],
        csv_match=_split(g("CSV_MATCH")),
        units=max(1, _get_int(key + "UNITS", 1)),
        base_price=_get_float(key + "BASE_PRICE"),
        min_price=_get_float(key + "MIN_PRICE"),
        max_price=_get_float(key + "MAX_PRICE"),
        max_guests=_get_int(key + "MAX_GUESTS", 0) or None,
        address=g("ADDRESS"),
        city=g("CITY"),
        checkin_from=g("CHECKIN_FROM", "15:00"),
        checkin_until=g("CHECKIN_UNTIL", "22:00"),
        checkout_until=g("CHECKOUT_UNTIL", "10:00"),
        wifi_name=g("WIFI_NAME"),
        wifi_password=g("WIFI_PASSWORD"),
        host_name=g("HOST_NAME", _get("HOST_NAME")),
        host_phone=g("HOST_PHONE", _get("HOST_PHONE")),
        checkin_instructions=g("CHECKIN_INSTRUCTIONS"),
        parking_info=g("PARKING_INFO"),
        house_rules=g("HOUSE_RULES"),
        review_link=g("REVIEW_LINK"),
    )


def load_settings() -> Settings:
    mode = (_get("DATA_SOURCE", "auto") or "auto").lower()
    if mode not in {"auto", "mock", "real"}:
        mode = "auto"
    return Settings(
        data_source=mode,
        exports_dir=_resolve_path(_get("EXPORTS_DIR", "./data/exports") or "./data/exports"),
        ical_cache_minutes=_get_int("ICAL_CACHE_MINUTES", 15),
        ical_timeout_seconds=_get_float("ICAL_TIMEOUT_SECONDS", 20.0) or 20.0,
        currency=_get("CURRENCY", "EUR") or "EUR",
        default_commission_pct=_get_float("DEFAULT_COMMISSION_PCT", 15.0) or 15.0,
        payment_fee_pct=_get_float("PAYMENT_FEE_PCT", 0.0) or 0.0,
        include_sample_files=(_get("INCLUDE_SAMPLE_FILES", "false") or "false").lower()
        in {"1", "true", "yes", "si", "sì"},
        properties=[_load_property(pid) for pid in _split(_get("PROPERTIES"))],
    )
