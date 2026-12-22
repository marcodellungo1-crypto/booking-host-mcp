"""Fonte CSV_EXPORT: file CSV/XLSX scaricati dall'Extranet Booking.com.

Extranet → Prenotazioni → (filtra per date) → Scarica. Oppure Finanze → Estratti /
Panoramica pagamenti. I nomi colonna variano per lingua dell'Extranet (IT/EN) e
nel tempo: qui vengono normalizzati tramite una tabella di alias.

File che iniziano con "_" (es. il file di esempio) vengono ignorati, a meno che
INCLUDE_SAMPLE_FILES=true.
"""

from __future__ import annotations

import csv
import io
import logging
import re
import unicodedata
from datetime import date, datetime
from pathlib import Path

from ..config import PropertyConfig, Settings
from ..models import CalendarBlock, Reservation
from .base import DataSource, overlaps

log = logging.getLogger(__name__)

SUPPORTED_EXT = {".csv", ".txt", ".xlsx", ".xlsm"}


def norm_header(h: str) -> str:
    h = unicodedata.normalize("NFKD", str(h)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9%]", "", h.lower())


# alias normalizzati (senza spazi, accenti, punteggiatura) -> campo canonico
ALIASES: dict[str, list[str]] = {
    "reservation_id": [
        "booknumber", "bookingnumber", "bookingid", "reservationnumber", "reservationid",
        "numeroprenotazione", "numerodiprenotazione", "nprenotazione", "idprenotazione",
        "prenotazionen", "confirmationnumber", "numerodiconferma", "id",
    ],
    "guest_name": [
        "guestnames", "guestname", "guest", "nomeospitei", "nomeospite", "nomeospiti",
        "nomedellospite", "nomiospiti", "ospiteprincipale", "nomeecognome",
    ],
    "booker_name": ["bookedby", "booker", "bookername", "prenotatoda", "nomeprenotante"],
    "check_in": ["checkin", "arrival", "arrivaldate", "checkindate", "arrivo", "dataarrivo", "datadiarrivo"],
    "check_out": [
        "checkout", "departure", "departuredate", "checkoutdate", "partenza",
        "datapartenza", "datadipartenza",
    ],
    "booked_on": [
        "bookedon", "bookingdate", "reservationdate", "createdat", "prenotatoil",
        "dataprenotazione", "datadiprenotazione", "datadellaprenotazione",
    ],
    "status": ["status", "bookingstatus", "reservationstatus", "stato", "statoprenotazione"],
    "guests": [
        "persons", "people", "guests", "numberofguests", "nofguests", "persone", "ospiti",
        "numeroospiti", "numerodiospiti", "numeropersone", "occupancy",
    ],
    "adults": ["adults", "adulti", "numeroadulti"],
    "children": ["children", "bambini", "numerobambini", "childrenages"],
    "price": [
        "price", "totalprice", "finalprice", "originalamount", "totalamount", "amount",
        "prezzo", "prezzofinale", "prezzototale", "importo", "importototale", "importolordo",
        "tariffa", "totale",
    ],
    "commission_pct": ["commission%", "commissionpercent", "commissionpct", "commissionrate",
                        "commissione%", "percentualecommissione", "%commissione"],
    "commission_amount": ["commissionamount", "commission", "importocommissione", "commissione",
                          "commissioneimporto"],
    "currency": ["currency", "valuta"],
    "payment_status": ["paymentstatus", "statopagamento", "statodelpagamento"],
    "payment_method": ["paymentmethod", "metodopagamento", "metododipagamento", "paymenttype"],
    "booker_country": ["bookercountry", "country", "paese", "nazione", "nazionalita", "paesedelprenotante"],
    "remarks": ["remarks", "specialrequests", "note", "notes", "richiestespeciali", "osservazioni", "commenti"],
    "property": ["property", "propertyname", "hotelname", "hotel", "struttura", "nomestruttura",
                 "nomedellastruttura", "propertyid", "idstruttura"],
    "unit_type": ["unittype", "roomtype", "room", "rooms", "unita", "tipologiaunita",
                  "tipologiacamera", "tipodialloggio", "alloggio", "camere"],
    "nights": ["durationnights", "nights", "lengthofstay", "notti", "duratanotti", "durata"],
    "phone": ["phonenumber", "phone", "telefono", "numeroditelefono"],
}
_ALIAS_LOOKUP = {alias: field for field, aliases in ALIASES.items() for alias in aliases}

IT_MONTHS = {
    "gen": 1, "feb": 2, "mar": 3, "apr": 4, "mag": 5, "giu": 6,
    "lug": 7, "ago": 8, "set": 9, "ott": 10, "nov": 11, "dic": 12,
}
EN_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def parse_date(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    if not s:
        return None
    s = s.split("T")[0] if re.match(r"^\d{4}-\d{2}-\d{2}T", s) else s
    s_date = re.split(r"\s+\d{1,2}:\d{2}", s)[0].strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y", "%d-%m-%Y", "%Y/%m/%d", "%d/%m/%y"):
        try:
            return datetime.strptime(s_date, fmt).date()
        except ValueError:
            pass
    # "12 lug 2025", "12 July 2025", "July 12, 2025", "12-Jul-2025"
    m = re.match(r"^(\d{1,2})[\s\-]+([A-Za-zÀ-ú]+)\.?[\s\-,]+(\d{4})$", s_date)
    if m:
        d, mon, y = m.groups()
        k = mon[:3].lower()
        month = IT_MONTHS.get(k) or EN_MONTHS.get(k)
        if month:
            return date(int(y), month, int(d))
    m = re.match(r"^([A-Za-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})$", s_date)
    if m:
        mon, d, y = m.groups()
        month = EN_MONTHS.get(mon[:3].lower())
        if month:
            return date(int(y), month, int(d))
    return None


CURRENCY_SYMBOLS = {"€": "EUR", "$": "USD", "£": "GBP", "CHF": "CHF"}


def parse_money(value) -> tuple[float | None, str | None]:
    """'1.234,56 EUR' / '€ 450,00' / '450.00 EUR' / 1234.5 -> (valore, valuta)."""
    if value is None:
        return None, None
    if isinstance(value, (int, float)):
        return float(value), None
    s = str(value).strip()
    if not s:
        return None, None
    currency = None
    m = re.search(r"\b([A-Z]{3})\b", s)
    if m:
        currency = m.group(1)
    for sym, code in CURRENCY_SYMBOLS.items():
        if sym in s:
            currency = currency or code
    num = re.sub(r"[^0-9,.\-]", "", s)
    if not num or num in {"-", ".", ","}:
        return None, currency
    if "," in num and "." in num:
        if num.rfind(",") > num.rfind("."):
            num = num.replace(".", "").replace(",", ".")
        else:
            num = num.replace(",", "")
    elif "," in num:
        # "1,234" / "1,234,567" = migliaia all'inglese; "450,5" / "450,50" = decimali
        num = num.replace(",", "") if re.fullmatch(r"-?\d{1,3}(,\d{3})+", num) else num.replace(",", ".")
    elif "." in num:
        # "1.234" / "1.234.567" = migliaia all'italiana; "450.50" = decimali
        if re.fullmatch(r"-?\d{1,3}(\.\d{3})+", num) and not num.lstrip("-").startswith("0."):
            num = num.replace(".", "")
    try:
        return float(num), currency
    except ValueError:
        return None, currency


def parse_int(value) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    m = re.search(r"\d+", str(value))
    return int(m.group()) if m else None


def parse_pct(value) -> float | None:
    v, _ = parse_money(str(value).replace("%", "")) if value is not None else (None, None)
    if v is None:
        return None
    return v * 100 if 0 < v < 1 else v


def normalize_status(raw: str | None) -> str:
    s = (raw or "").strip().lower()
    if not s:
        return "confirmed"
    if "no_show" in s or "no show" in s or "noshow" in s or "mancata" in s:
        return "no_show"
    if "cancel" in s or "annull" in s or "cancell" in s:
        return "cancelled"
    return "confirmed"


def _read_rows(path: Path) -> list[dict]:
    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb.worksheets[0]
        rows = list(ws.iter_rows(values_only=True))
        wb.close()
        if not rows:
            return []
        # salta eventuali righe di titolo: header = prima riga con >=3 celle piene
        hi = next((i for i, r in enumerate(rows) if sum(1 for c in r if c not in (None, "")) >= 3), 0)
        header = [str(c) if c is not None else "" for c in rows[hi]]
        return [dict(zip(header, r)) for r in rows[hi + 1 :] if any(c not in (None, "") for c in r)]

    raw = path.read_bytes()
    text = None
    for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            if enc == "utf-16" and "\x00" in text:
                continue
            break
        except UnicodeDecodeError:
            continue
    text = text or raw.decode("latin-1", errors="replace")
    sample = text[:5000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delim = dialect.delimiter
    except csv.Error:
        delim = ";" if sample.count(";") > sample.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delim)
    return [r for r in reader if any((v or "").strip() for v in r.values() if isinstance(v, str))]


def _map_headers(headers: list[str]) -> dict[str, str]:
    """header originale -> campo canonico (il primo match vince)."""
    mapping: dict[str, str] = {}
    used: set[str] = set()
    for h in headers:
        if h is None:
            continue
        n = norm_header(h)
        field = _ALIAS_LOOKUP.get(n)
        if field in {"commission_amount"} and "%" in str(h):
            field = "commission_pct"
        if field and field not in used:
            mapping[h] = field
            used.add(field)
    return mapping


class CSVSource(DataSource):
    name = "csv"

    def __init__(self, settings: Settings, properties: list[PropertyConfig]):
        self.settings = settings
        self.properties = properties
        self._signature: tuple | None = None
        self._reservations: list[Reservation] = []
        self.warnings: list[str] = []
        self.loaded_at: datetime | None = None
        self.files: list[Path] = []

    # -------------------------------------------------------------- file discovery
    def list_files(self) -> list[Path]:
        d = self.settings.exports_dir
        if not d.exists():
            return []
        files = []
        for p in sorted(d.iterdir()):
            if not p.is_file() or p.suffix.lower() not in SUPPORTED_EXT:
                continue
            if p.name.startswith((".", "~$")):
                continue
            if p.name.startswith("_") and not self.settings.include_sample_files:
                continue
            files.append(p)
        return files

    def _assign_property(self, prop_label: str | None, filename: str) -> str | None:
        if len(self.properties) == 1:
            return self.properties[0].id
        hay_label = (prop_label or "").lower()
        hay_file = filename.lower()
        for p in self.properties:
            keys = [k.lower() for k in (p.csv_match or [])] + [p.name.lower(), p.id.lower()]
            if hay_label and any(k and (k in hay_label or hay_label in k) for k in keys):
                return p.id
        for p in self.properties:
            keys = [k.lower() for k in (p.csv_match or [])] + [p.id.lower(), p.name.lower().replace(" ", "_")]
            if any(k and k in hay_file for k in keys):
                return p.id
        return None

    def _load(self) -> None:
        files = self.list_files()
        sig = tuple((str(f), f.stat().st_mtime, f.stat().st_size) for f in files)
        if sig == self._signature:
            return
        self._signature = sig
        self.files = files
        self.warnings = []
        by_id: dict[str, tuple[float, Reservation]] = {}
        for f in files:
            try:
                rows = _read_rows(f)
            except Exception as exc:
                self.warnings.append(f"{f.name}: impossibile leggere ({exc})")
                continue
            if not rows:
                continue
            mapping = _map_headers(list(rows[0].keys()))
            fields = set(mapping.values())
            if not {"check_in", "check_out"} <= fields:
                self.warnings.append(
                    f"{f.name}: colonne Arrivo/Partenza non riconosciute (trovate: {list(rows[0].keys())[:10]})"
                )
                continue
            mtime = f.stat().st_mtime
            for i, row in enumerate(rows, start=2):
                rec = {canon: row.get(orig) for orig, canon in mapping.items()}
                res = self._row_to_reservation(rec, f.name, i)
                if res is None:
                    continue
                prev = by_id.get(res.reservation_id)
                if prev is None or mtime >= prev[0]:
                    by_id[res.reservation_id] = (mtime, res)
        self._reservations = sorted((r for _, r in by_id.values()), key=lambda r: r.check_in)
        self.loaded_at = datetime.now()
        unassigned = sum(1 for r in self._reservations if r.property_id is None)
        if unassigned:
            self.warnings.append(
                f"{unassigned} prenotazioni non associate a nessuna struttura: imposta "
                "PROPERTY_<ID>_CSV_MATCH con il nome struttura presente nel CSV o nel nome file."
            )

    def _row_to_reservation(self, rec: dict, filename: str, line: int) -> Reservation | None:
        ci, co = parse_date(rec.get("check_in")), parse_date(rec.get("check_out"))
        if not ci or not co:
            return None
        price, cur = parse_money(rec.get("price"))
        comm_amt, cur2 = parse_money(rec.get("commission_amount"))
        comm_pct = parse_pct(rec.get("commission_pct"))
        if comm_amt is not None and comm_pct is None and price and 0 < comm_amt < 100 and "%" in str(rec.get("commission_amount")):
            comm_pct, comm_amt = comm_amt, None
        currency = (str(rec.get("currency")).strip().upper() if rec.get("currency") else None) or cur or cur2 or self.settings.currency
        adults, children = parse_int(rec.get("adults")), parse_int(rec.get("children"))
        guests = parse_int(rec.get("guests"))
        if guests is None and (adults or children):
            guests = (adults or 0) + (children or 0)
        rid = str(rec.get("reservation_id") or "").strip()
        if rid.endswith(".0"):
            rid = rid[:-2]
        rid = rid or f"{filename}:{line}"
        guest = str(rec.get("guest_name") or rec.get("booker_name") or "Ospite").strip()
        raw_status = str(rec.get("status")).strip() if rec.get("status") not in (None, "") else None
        prop_label = str(rec.get("property")).strip() if rec.get("property") else None
        try:
            return Reservation(
                reservation_id=rid,
                property_id=self._assign_property(prop_label, filename),
                property_label=prop_label,
                guest_name=guest,
                booker_name=(str(rec["booker_name"]).strip() if rec.get("booker_name") else None),
                check_in=ci,
                check_out=co,
                status=normalize_status(raw_status),
                raw_status=raw_status,
                guests=guests,
                adults=adults,
                children=children,
                price=price,
                commission_amount=comm_amt,
                commission_pct=comm_pct,
                currency=currency,
                booked_on=parse_date(rec.get("booked_on")),
                payment_status=(str(rec["payment_status"]).strip() if rec.get("payment_status") else None),
                payment_method=(str(rec["payment_method"]).strip() if rec.get("payment_method") else None),
                booker_country=(str(rec["booker_country"]).strip() if rec.get("booker_country") else None),
                unit_type=(str(rec["unit_type"]).strip() if rec.get("unit_type") else None),
                remarks=(str(rec["remarks"]).strip() if rec.get("remarks") else None),
                phone=(str(rec["phone"]).strip() if rec.get("phone") else None),
                source="csv",
                source_file=filename,
            )
        except Exception as exc:
            self.warnings.append(f"{filename} riga {line}: scartata ({exc})")
            return None

    # ----------------------------------------------------------------- interface
    def get_reservations(self, prop: PropertyConfig | None = None) -> list[Reservation]:
        self._load()
        if prop is None:
            return list(self._reservations)
        return [r for r in self._reservations if r.property_id == prop.id]

    def get_blocks(self, prop: PropertyConfig, start: date, end: date) -> list[CalendarBlock]:
        return [
            CalendarBlock(
                start=r.check_in,
                end=r.check_out,
                summary=f"{r.guest_name} ({r.reservation_id})",
                uid=r.reservation_id,
                source="csv",
            )
            for r in self.get_reservations(prop)
            if r.status == "confirmed" and overlaps(r.check_in, r.check_out, start, end)
        ]

    def has_data(self) -> bool:
        return bool(self.list_files())

    def last_updated(self, prop: PropertyConfig) -> datetime | None:
        self._load()
        mt = [datetime.fromtimestamp(f.stat().st_mtime) for f in self.files]
        return max(mt) if mt else None
