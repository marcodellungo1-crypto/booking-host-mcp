"""Booking Host MCP Server (FastMCP, trasporto stdio).

Avvio:  .venv/bin/python server.py          (Windows: .venv\\Scripts\\python.exe server.py)
Debug:  .venv/bin/mcp dev server.py          (MCP Inspector)

ATTENZIONE: in stdio lo stdout è riservato al protocollo MCP → log solo su stderr.
"""

from __future__ import annotations

import logging
import sys
import unicodedata
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated, Literal

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP
from pydantic import Field, ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parent))

from booking_mcp import config as cfg  # noqa: E402
from booking_mcp.analytics import build_availability, build_price_checklist, commission_of, compute_revenue  # noqa: E402
from booking_mcp.messages import draft  # noqa: E402
from booking_mcp.models import (  # noqa: E402
    AvailabilityInput,
    AvailabilityResult,
    MessageInput,
    MessageResult,
    PriceChecklistInput,
    PriceChecklistResult,
    PropertyInfo,
    PropertyList,
    Reservation,
    ReservationSearchInput,
    ReservationSearchResult,
    ReservationView,
    RevenueInput,
    RevenueResult,
)
from booking_mcp.sources import BookingDataSource, mask_url  # noqa: E402

logging.basicConfig(
    level=logging.INFO, stream=sys.stderr, format="%(asctime)s [booking-mcp] %(levelname)s %(message)s"
)
log = logging.getLogger("booking-mcp")

mcp = FastMCP(
    "booking-host",
    instructions=(
        "Strumenti per un host Booking.com che gestisce le strutture direttamente dall'Extranet "
        "(senza Channel Manager). Fonti: feed iCal (disponibilità), export CSV/XLSX dell'Extranet "
        "(prenotazioni, importi), oppure dati DEMO. Non è possibile modificare prezzi o inviare "
        "messaggi su Booking.com: i tool producono analisi, bozze e checklist da applicare a mano. "
        "Inizia con list_properties per conoscere gli ID delle strutture. Le date sono ISO YYYY-MM-DD; "
        "nei periodi la data 'end' è esclusiva (giorno di check-out)."
    ),
)

# ------------------------------------------------------------------ data source
_ds: BookingDataSource | None = None
_ds_sig: tuple | None = None


def _signature() -> tuple:
    env_mtime = cfg.ENV_FILE.stat().st_mtime if cfg.ENV_FILE.exists() else 0
    exports = cfg.load_settings().exports_dir
    files = tuple(sorted(p.name for p in exports.iterdir())) if exports.exists() else ()
    return env_mtime, files


def ds() -> BookingDataSource:
    """Ricrea la sorgente se cambiano .env o l'elenco file in data/exports (no riavvio)."""
    global _ds, _ds_sig
    sig = _signature()
    if _ds is None or sig != _ds_sig:
        if _ds is not None:
            load_dotenv(cfg.ENV_FILE, override=True)
        old_feeds = _ds.ical._feeds if _ds else {}
        _ds = BookingDataSource(cfg.load_settings())
        _ds.ical._feeds.update(old_feeds)
        _ds_sig = sig
        log.info("Data source: %s (%s)", _ds.mode, _ds.reason)
    return _ds


def _validate(model, **kwargs):
    try:
        return model(**kwargs)
    except ValidationError as e:
        msgs = "; ".join(f"{'.'.join(map(str, err['loc'])) or 'input'}: {err['msg']}" for err in e.errors())
        raise ValueError(f"Parametri non validi → {msgs}") from None


def _fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()


# ======================================================================== TOOLS

READ_ONLY = {"readOnlyHint": True, "openWorldHint": False}


@mcp.tool(annotations=READ_ONLY)
def list_properties() -> PropertyList:
    """Elenca le strutture configurate: nome, ID, feed iCal collegati (URL mascherato),
    stato dei feed, numero prenotazioni importate dai CSV e data dell'ultimo aggiornamento.
    Indica anche se il server sta usando dati reali o DEMO e perché."""
    src = ds()
    out = []
    for p in src.properties:
        warnings: list[str] = []
        ical_status = src.ical.feed_status(p) if (src.mode == "real" and p.ical_urls) else []
        for st in ical_status:
            if not st["ok"]:
                warnings.append(f"Feed iCal non raggiungibile: {st['error']}")
        res = src.get_reservations(p)
        if src.mode == "real" and not p.ical_urls:
            warnings.append("Nessun feed iCal: la disponibilità è ricavata solo dai CSV (potrebbe non essere aggiornata).")
        if src.mode == "real" and not res:
            warnings.append("Nessuna prenotazione CSV associata a questa struttura.")
        files = sorted({r.source_file for r in res if r.source_file})
        out.append(
            PropertyInfo(
                id=p.id,
                name=p.name,
                data_source=src.availability_source(p),
                ical_urls=[mask_url(u) for u in p.ical_urls],
                ical_status=ical_status,
                csv_reservations=len(res),
                csv_files=files,
                units=p.units,
                base_price=p.base_price,
                last_updated=src.last_updated(p),
                warnings=warnings,
            )
        )
    if src.warnings() and out:
        out[0].warnings.extend(src.warnings())
    return PropertyList(mode=src.mode, mode_reason=src.reason,
                        exports_dir=str(src.settings.exports_dir), properties=out)


@mcp.tool(annotations=READ_ONLY)
def get_availability_calendar(
    property_id: Annotated[str, Field(description="ID struttura (da list_properties)")],
    start_date: Annotated[date, Field(description="Prima notte da analizzare (YYYY-MM-DD)")],
    end_date: Annotated[date, Field(description="Data fine ESCLUSIVA (YYYY-MM-DD), max 2 anni")],
) -> AvailabilityResult:
    """Legge i feed iCal della struttura e restituisce periodi liberi e occupati
    nell'intervallo [start_date, end_date), con tasso di occupazione ed elenco notti libere.
    Se la struttura non ha iCal usa le prenotazioni confermate dei CSV."""
    q = _validate(AvailabilityInput, property_id=property_id, start_date=start_date, end_date=end_date)
    src = ds()
    prop = src.get_property(q.property_id)
    blocks = src.get_blocks(prop, q.start_date, q.end_date)
    result = build_availability(prop, blocks, q.start_date, q.end_date, src.availability_source(prop))
    if src.availability_source(prop) == "ical":
        for st in src.ical.feed_status(prop):
            if not st["ok"]:
                result.warnings.append(f"Feed {st['url']} non letto ({st['error']}): dati possibilmente incompleti.")
    elif src.availability_source(prop) == "csv":
        result.warnings.append("Disponibilità ricavata dai CSV: aggiungi l'URL iCal per dati in tempo reale.")
    return result


def _view(r: Reservation, settings) -> ReservationView:
    net = None
    if r.price is not None and r.status != "cancelled":
        comm, _ = commission_of(r, settings)
        net = round(r.price - comm, 2)
    return ReservationView(
        reservation_id=r.reservation_id, property_id=r.property_id, guest_name=r.guest_name,
        check_in=r.check_in, check_out=r.check_out, nights=r.nights, guests=r.guests,
        status=r.status, raw_status=r.raw_status, price=r.price,
        commission_amount=r.commission_amount if r.commission_amount is not None else (
            commission_of(r, settings)[0] if r.price is not None else None),
        net_estimate=net, currency=r.currency, booked_on=r.booked_on,
        payment_status=r.payment_status, booker_country=r.booker_country, remarks=r.remarks,
        source_file=r.source_file,
    )


@mcp.tool(annotations=READ_ONLY)
def search_reservations(
    property_id: Annotated[str | None, Field(description="ID struttura; ometti per tutte")] = None,
    guest_name: Annotated[str | None, Field(description="Nome/cognome ospite (anche parziale, accenti ignorati)")] = None,
    reservation_id: Annotated[str | None, Field(description="Numero prenotazione Booking")] = None,
    check_in_from: Annotated[date | None, Field(description="Check-in a partire da (incluso)")] = None,
    check_in_to: Annotated[date | None, Field(description="Check-in fino a (incluso)")] = None,
    check_out_from: Annotated[date | None, Field(description="Check-out a partire da (incluso)")] = None,
    check_out_to: Annotated[date | None, Field(description="Check-out fino a (incluso)")] = None,
    status: Annotated[Literal["all", "confirmed", "cancelled", "no_show"], Field(description="Filtro stato")] = "all",
    limit: Annotated[int, Field(ge=1, le=500, description="Numero massimo risultati")] = 50,
) -> ReservationSearchResult:
    """Cerca le prenotazioni importate dagli export CSV/XLSX dell'Extranet filtrando per
    ospite, numero prenotazione, date di check-in/check-out e stato. Restituisce importi,
    commissioni, netto stimato, ospiti e note."""
    q = _validate(ReservationSearchInput, property_id=property_id, guest_name=guest_name,
                  reservation_id=reservation_id, check_in_from=check_in_from, check_in_to=check_in_to,
                  check_out_from=check_out_from, check_out_to=check_out_to, status=status, limit=limit)
    src = ds()
    prop = src.get_property(q.property_id) if q.property_id else None
    items = src.get_reservations(prop)
    tokens = _fold(q.guest_name).split() if q.guest_name else []

    def ok(r: Reservation) -> bool:
        if q.reservation_id and q.reservation_id.strip() not in r.reservation_id:
            return False
        if tokens:
            hay = _fold(f"{r.guest_name} {r.booker_name or ''}")
            if not all(t in hay for t in tokens):
                return False
        if q.status != "all" and r.status != q.status:
            return False
        if q.check_in_from and r.check_in < q.check_in_from:
            return False
        if q.check_in_to and r.check_in > q.check_in_to:
            return False
        if q.check_out_from and r.check_out < q.check_out_from:
            return False
        if q.check_out_to and r.check_out > q.check_out_to:
            return False
        return True

    matches = [r for r in items if ok(r)]
    warnings = list(src.warnings())
    if src.mode == "real" and not items:
        warnings.append(f"Nessuna prenotazione importata: salva gli export dell'Extranet in {src.settings.exports_dir}")
    return ReservationSearchResult(
        total_matches=len(matches),
        returned=min(len(matches), q.limit),
        reservations=[_view(r, src.settings) for r in matches[: q.limit]],
        warnings=warnings,
    )


@mcp.tool(annotations=READ_ONLY)
def calculate_revenue_stats(
    start_date: Annotated[date, Field(description="Inizio periodo (incluso), es. 2026-01-01")],
    end_date: Annotated[date, Field(description="Fine periodo (esclusa), es. 2027-01-01")],
    property_id: Annotated[str | None, Field(description="ID struttura; ometti per il totale di tutte")] = None,
    group_by: Annotated[Literal["month", "year"], Field(description="Raggruppa per mese o anno")] = "month",
    include_no_show: Annotated[bool, Field(description="Conta i no-show come incassati")] = False,
) -> RevenueResult:
    """Calcola dai dati CSV: incasso lordo, commissioni Booking.com, netto stimato,
    tasso di occupazione, ADR (prezzo medio a notte), RevPAR, durata media soggiorno e
    tasso di cancellazione, per mese o per anno."""
    q = _validate(RevenueInput, property_id=property_id, start_date=start_date, end_date=end_date,
                  group_by=group_by, include_no_show=include_no_show)
    src = ds()
    if q.property_id:
        props = [src.get_property(q.property_id)]
    else:
        props = src.properties
    res = [r for p in props for r in src.get_reservations(p)]
    units = sum(p.units for p in props)
    buckets, totals, notes = compute_revenue(res, q.start_date, q.end_date, q.group_by, units,
                                             src.settings, q.include_no_show)
    currencies = {r.currency for r in res}
    if len(currencies) > 1:
        notes.append(f"Attenzione: valute multiple nei dati ({', '.join(sorted(currencies))}), somme non convertite.")
    if src.mode == "mock":
        notes.append("Dati DEMO: aggiungi i tuoi export in data/exports/ per numeri reali.")
    return RevenueResult(
        property_id=props[0].id if len(props) == 1 else None,
        property_name=props[0].name if len(props) == 1 else "Tutte le strutture",
        start_date=q.start_date, end_date=q.end_date, group_by=q.group_by,
        currency=next(iter(currencies)) if len(currencies) == 1 else src.settings.currency,
        buckets=buckets, totals=totals, notes=notes,
    )


@mcp.tool(annotations=READ_ONLY)
def draft_guest_message(
    message_type: Annotated[
        Literal["checkin_instructions", "welcome", "checkout_reminder", "review_request"],
        Field(description="Tipo di messaggio"),
    ],
    reservation_id: Annotated[str | None, Field(description="Numero prenotazione (preferito)")] = None,
    guest_name: Annotated[str | None, Field(description="In alternativa: nome ospite")] = None,
    property_id: Annotated[str | None, Field(description="ID struttura (restringe la ricerca)")] = None,
    language: Annotated[Literal["it", "en", "both"], Field(description="Lingua della bozza")] = "both",
    extra_notes: Annotated[str | None, Field(description="Testo aggiuntivo da inserire prima della firma")] = None,
) -> MessageResult:
    """Genera bozze di messaggi per l'ospite (benvenuto, istruzioni check-in, promemoria
    check-out, richiesta recensione) in italiano e/o inglese, personalizzate con i dati
    della prenotazione e della struttura. NON invia nulla: copia il testo nei Messaggi
    dell'Extranet o nell'app Pulse."""
    q = _validate(MessageInput, message_type=message_type, reservation_id=reservation_id,
                  guest_name=guest_name, property_id=property_id, language=language,
                  extra_notes=extra_notes)
    src = ds()
    prop_filter = src.get_property(q.property_id) if q.property_id else None
    items = src.get_reservations(prop_filter)
    notes: list[str] = []
    if q.reservation_id:
        cands = [r for r in items if r.reservation_id == q.reservation_id.strip()]
    else:
        toks = _fold(q.guest_name).split()
        cands = [r for r in items if all(t in _fold(r.guest_name) for t in toks)]
    if not cands:
        raise ValueError("Prenotazione non trovata: usa search_reservations per trovare il numero corretto.")
    today = date.today()
    active = [r for r in cands if r.status == "confirmed"] or cands
    # preferisci la prenotazione in corso/futura più vicina, altrimenti la più recente
    upcoming = sorted([r for r in active if r.check_out >= today], key=lambda r: r.check_in)
    r = upcoming[0] if upcoming else max(active, key=lambda r: r.check_in)
    if len(cands) > 1:
        notes.append(f"{len(cands)} prenotazioni corrispondenti: scelta la {r.reservation_id} "
                     f"({r.check_in:%d/%m/%Y}). Specifica reservation_id per un'altra.")
    if r.status != "confirmed":
        notes.append(f"Attenzione: la prenotazione risulta '{r.status}'.")
    prop = next((p for p in src.properties if p.id == r.property_id), None) or prop_filter or src.properties[0]
    langs = ["it", "en"] if q.language == "both" else [q.language]
    drafts, missing = [], set()
    for lg in langs:
        d, m = draft(q.message_type, r, prop, lg, q.extra_notes)
        drafts.append(d)
        missing |= m
    if missing:
        notes.append("Completa nel .env: " + ", ".join(f"PROPERTY_{prop.id.upper()}_{m.upper()}" for m in sorted(missing)))
    return MessageResult(reservation_id=r.reservation_id, guest_name=r.guest_name, property_name=prop.name,
                         message_type=q.message_type, drafts=drafts,
                         missing_fields=sorted(missing), notes=notes)


@mcp.tool(annotations=READ_ONLY)
def prepare_price_checklist(
    property_id: Annotated[str, Field(description="ID struttura")],
    start_date: Annotated[date | None, Field(description="Inizio analisi (default oggi)")] = None,
    days_ahead: Annotated[int, Field(ge=7, le=365, description="Giorni da analizzare")] = 60,
    base_price: Annotated[float | None, Field(gt=0, description="Prezzo base a notte (default da .env/storico)")] = None,
    min_price: Annotated[float | None, Field(gt=0, description="Prezzo minimo da non superare al ribasso")] = None,
    max_price: Annotated[float | None, Field(gt=0, description="Prezzo massimo")] = None,
    last_minute_days: Annotated[int, Field(ge=0, le=30, description="Soglia giorni per sconto last minute")] = 7,
    orphan_max_nights: Annotated[int, Field(ge=1, le=7, description="Gap tra due prenotazioni considerato 'orfano'")] = 3,
) -> PriceChecklistResult:
    """Analizza i buchi del calendario (notti orfane tra due prenotazioni, last minute,
    weekend, periodi lunghi liberi) e genera una checklist con prezzi e soggiorno minimo
    suggeriti, da applicare MANUALMENTE in Extranet → Tariffe e disponibilità → Calendario
    (Booking.com non permette modifiche prezzi via API agli host diretti)."""
    q = _validate(PriceChecklistInput, property_id=property_id, start_date=start_date, days_ahead=days_ahead,
                  base_price=base_price, min_price=min_price, max_price=max_price,
                  last_minute_days=last_minute_days, orphan_max_nights=orphan_max_nights)
    src = ds()
    prop = src.get_property(q.property_id)
    start = q.start_date or date.today()
    end = start + timedelta(days=q.days_ahead)
    ext_start, ext_end = start - timedelta(days=14), end + timedelta(days=14)
    source = src.availability_source(prop)
    blocks = src.get_blocks(prop, ext_start, ext_end)
    window = build_availability(prop, blocks, start, end, source)
    extended = build_availability(prop, blocks, ext_start, ext_end, source)
    result = build_price_checklist(
        prop, window, extended, src.get_reservations(prop),
        base_price=q.base_price, min_price=q.min_price, max_price=q.max_price,
        last_minute_days=q.last_minute_days, orphan_max_nights=q.orphan_max_nights,
        currency=src.settings.currency,
    )
    if src.mode == "mock":
        result.warnings.append("Dati DEMO: i suggerimenti non riguardano il tuo calendario reale.")
    return result


def main() -> None:
    src = ds()
    log.info("Avvio server MCP 'booking-host' – modalità %s, %d strutture", src.mode, len(src.properties))
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
