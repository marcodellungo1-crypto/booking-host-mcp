"""Logica di business: disponibilità, KPI di incasso, checklist prezzi."""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, timedelta

from .config import PropertyConfig, Settings
from .models import (
    AvailabilityResult,
    CalendarBlock,
    GapAction,
    NightSuggestion,
    Period,
    PriceChecklistResult,
    Reservation,
    RevenueBucket,
)

WEEKDAYS_IT = ["lun", "mar", "mer", "gio", "ven", "sab", "dom"]

# notti ad alta domanda in Italia (festività fisse e vigilie), (mese, giorno)
HIGH_DEMAND_NIGHTS = {
    (12, 24): "Vigilia di Natale", (12, 25): "Natale", (12, 26): "Santo Stefano",
    (12, 30): "Capodanno", (12, 31): "Capodanno", (1, 5): "Epifania",
    (4, 24): "25 Aprile", (4, 30): "1° Maggio", (6, 1): "Festa della Repubblica",
    (8, 14): "Ferragosto", (8, 15): "Ferragosto", (10, 31): "Ognissanti", (12, 7): "Immacolata",
}


def daterange(start: date, end: date):
    d = start
    while d < end:
        yield d
        d += timedelta(days=1)


# ============================================================== disponibilità


def nightly_occupancy(blocks: list[CalendarBlock], start: date, end: date) -> dict[date, list[str]]:
    occ: dict[date, list[str]] = defaultdict(list)
    for b in blocks:
        for d in daterange(max(b.start, start), min(b.end, end)):
            occ[d].append(b.summary or "Occupato")
    return occ


def build_availability(
    prop: PropertyConfig, blocks: list[CalendarBlock], start: date, end: date, source: str
) -> AvailabilityResult:
    occ = nightly_occupancy(blocks, start, end)
    units = prop.units

    def status_of(d: date) -> str:
        n = len(occ.get(d, []))
        if n == 0:
            return "free"
        return "occupied" if n >= units else "partial"

    periods: list[Period] = []
    free_dates: list[date] = []
    cur_status, cur_start, cur_details = None, start, []
    for d in daterange(start, end):
        st = status_of(d)
        if st == "free":
            free_dates.append(d)
        if st != cur_status:
            if cur_status is not None:
                periods.append(Period(start=cur_start, end=d, nights=(d - cur_start).days,
                                      status=cur_status, details=sorted(set(cur_details))))
            cur_status, cur_start, cur_details = st, d, []
        cur_details.extend(occ.get(d, []))
    if cur_status is not None:
        periods.append(Period(start=cur_start, end=end, nights=(end - cur_start).days,
                              status=cur_status, details=sorted(set(cur_details))))

    total = (end - start).days
    occupied = sum(1 for d in daterange(start, end) if status_of(d) == "occupied")
    return AvailabilityResult(
        property_id=prop.id,
        property_name=prop.name,
        start_date=start,
        end_date=end,
        source=source,
        total_nights=total,
        occupied_nights=occupied,
        free_nights=len(free_dates),
        occupancy_pct=round(100 * occupied / total, 1) if total else 0.0,
        periods=periods,
        free_dates=free_dates,
    )


# =================================================================== incassi


def _bucket_key(d: date, group_by: str) -> str:
    return f"{d.year}" if group_by == "year" else f"{d.year}-{d.month:02d}"


def _bucket_bounds(key: str, group_by: str) -> tuple[date, date]:
    if group_by == "year":
        y = int(key)
        return date(y, 1, 1), date(y + 1, 1, 1)
    y, m = map(int, key.split("-"))
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1]) + timedelta(days=1)


def commission_of(r: Reservation, settings: Settings) -> tuple[float, bool]:
    """(commissione, stimata?)"""
    if r.commission_amount is not None:
        return r.commission_amount, False
    pct = r.commission_pct if r.commission_pct is not None else settings.default_commission_pct
    return round((r.price or 0) * pct / 100, 2), True


def compute_revenue(
    reservations: list[Reservation],
    start: date,
    end: date,
    group_by: str,
    units: int,
    settings: Settings,
    include_no_show: bool = False,
) -> tuple[list[RevenueBucket], RevenueBucket, list[str]]:
    notes: list[str] = []
    counted_status = {"confirmed"} | ({"no_show"} if include_no_show else set())
    agg: dict[str, dict] = defaultdict(lambda: defaultdict(float))
    estimated_comm = 0
    missing_price = 0

    keys = []
    for d in daterange(start, end):
        k = _bucket_key(d, group_by)
        if k not in keys:
            keys.append(k)
        agg[k]["nights_available"] += units

    for r in reservations:
        if start <= r.check_in < end:
            k = _bucket_key(r.check_in, group_by)
            if r.status == "cancelled":
                agg[k]["cancellations"] += 1
            agg[k]["bookings_all"] += 1
            if r.status in counted_status:
                agg[k]["reservations"] += 1
                agg[k]["stay_nights"] += r.nights
        if r.status not in counted_status or r.nights == 0:
            continue
        if r.price is None:
            missing_price += 1
            continue
        comm, est = commission_of(r, settings)
        estimated_comm += est
        per_night = r.price / r.nights
        comm_night = comm / r.nights
        for d in daterange(max(r.check_in, start), min(r.check_out, end)):
            k = _bucket_key(d, group_by)
            a = agg[k]
            a["nights_sold"] += 1
            a["gross"] += per_night
            a["commission"] += comm_night

    def make(period: str, a: dict) -> RevenueBucket:
        gross = a["gross"]
        fees = gross * settings.payment_fee_pct / 100
        ns, na = int(round(a["nights_sold"])), int(a["nights_available"])
        res, canc, allb = int(a["reservations"]), int(a["cancellations"]), int(a["bookings_all"])
        return RevenueBucket(
            period=period,
            reservations=res,
            cancellations=canc,
            cancellation_rate_pct=round(100 * canc / allb, 1) if allb else 0.0,
            nights_sold=ns,
            nights_available=na,
            occupancy_pct=round(100 * ns / na, 1) if na else 0.0,
            gross_revenue=round(gross, 2),
            commission=round(a["commission"], 2),
            payment_fees=round(fees, 2),
            net_revenue=round(gross - a["commission"] - fees, 2),
            adr=round(gross / ns, 2) if ns else 0.0,
            revpar=round(gross / na, 2) if na else 0.0,
            avg_length_of_stay=round(a["stay_nights"] / res, 2) if res else 0.0,
        )

    buckets = [make(k, agg[k]) for k in keys]
    tot: dict = defaultdict(float)
    for k in keys:
        for f, v in agg[k].items():
            tot[f] += v
    totals = make("TOTALE", tot)

    notes.append("Incasso ripartito per notte effettiva di soggiorno (un soggiorno a cavallo di due mesi conta in entrambi).")
    notes.append("Prenotazioni e cancellazioni sono conteggiate per mese/anno di check-in.")
    if estimated_comm:
        notes.append(
            f"{estimated_comm} prenotazioni senza importo commissione nel file: stimata al "
            f"{settings.default_commission_pct}% (DEFAULT_COMMISSION_PCT)."
        )
    if settings.payment_fee_pct:
        notes.append(f"Costi di pagamento stimati al {settings.payment_fee_pct}% del lordo (PAYMENT_FEE_PCT).")
    else:
        notes.append("Netto = lordo − commissioni Booking (nessun costo di pagamento: imposta PAYMENT_FEE_PCT se usi Payments by Booking.com). Tasse e cedolare secca esclusi.")
    if missing_price:
        notes.append(f"{missing_price} prenotazioni senza prezzo ignorate nel calcolo incassi.")
    if not include_no_show:
        notes.append("No-show esclusi (include_no_show=true per includerli).")
    return buckets, totals, notes


# ======================================================== checklist prezzi


def historical_adr_by_month(reservations: list[Reservation]) -> dict[int, float]:
    gross, nights = defaultdict(float), defaultdict(int)
    for r in reservations:
        if r.status != "confirmed" or not r.price or not r.nights:
            continue
        pn = r.price / r.nights
        for d in daterange(r.check_in, r.check_out):
            if d < date.today():
                gross[d.month] += pn
                nights[d.month] += 1
    return {m: gross[m] / nights[m] for m in gross if nights[m] >= 3}


def build_price_checklist(
    prop: PropertyConfig,
    availability: AvailabilityResult,
    extended: AvailabilityResult,
    reservations: list[Reservation],
    *,
    base_price: float | None,
    min_price: float | None,
    max_price: float | None,
    last_minute_days: int,
    orphan_max_nights: int,
    currency: str,
) -> PriceChecklistResult:
    today = date.today()
    warnings: list[str] = []
    hist = historical_adr_by_month(reservations)
    base_price = base_price or prop.base_price
    if base_price:
        ref_source = "prezzo base indicato" if base_price != prop.base_price else "PROPERTY_*_BASE_PRICE dal .env"
        if hist:
            ref_source += " + stagionalità dall'ADR storico mensile"
    elif hist:
        ref_source = "ADR storico mensile (CSV)"
    else:
        ref_source = "valore di default 100 (configura BASE_PRICE!)"
        warnings.append("Nessun prezzo base né storico: uso 100 come riferimento. Imposta PROPERTY_<ID>_BASE_PRICE.")
    overall_hist = sum(hist.values()) / len(hist) if hist else None

    def reference(d: date) -> float:
        if base_price and hist and overall_hist:
            # usa la stagionalità storica scalata sul prezzo base attuale
            return base_price * hist.get(d.month, overall_hist) / overall_hist
        if base_price:
            return base_price
        if hist:
            return hist.get(d.month, overall_hist)
        return 100.0

    floor = min_price or prop.min_price
    cap = max_price or prop.max_price

    # periodi liberi completi (con contesto: occupato prima/dopo?)
    # i periodi vengono dalla finestra estesa, così una notte orfana al bordo della
    # finestra viene riconosciuta guardando le prenotazioni appena fuori
    w_start, w_end = availability.start_date, availability.end_date
    periods = extended.periods
    gaps: list[GapAction] = []
    for i, p in enumerate(periods):
        if p.status != "free" or p.end <= w_start or p.start >= w_end:
            continue
        g_start, g_end = max(p.start, w_start, today), min(p.end, w_end)
        if g_end <= g_start:
            continue
        before_booked = i > 0 and periods[i - 1].status != "free"
        after_booked = i + 1 < len(periods) and periods[i + 1].status != "free"
        is_orphan = before_booked and after_booked and p.nights <= orphan_max_nights
        days_to_start = (g_start - today).days
        is_last_minute = days_to_start <= last_minute_days

        nights: list[NightSuggestion] = []
        for d in daterange(g_start, g_end):
            ref = reference(d)
            factor, reasons = 1.0, []
            weekend = d.weekday() in (4, 5)
            lead = (d - today).days
            if is_orphan:
                f = {1: 0.75, 2: 0.85}.get(p.nights, 0.9)
                factor *= f
                reasons.append(f"notte orfana tra due prenotazioni ({p.nights} n.): −{round((1 - f) * 100)}%")
            if lead <= last_minute_days:
                f = 0.8 if lead <= 2 else 0.88
                factor *= f
                reasons.append(f"last minute (tra {lead} gg): −{round((1 - f) * 100)}%")
            holiday = HIGH_DEMAND_NIGHTS.get((d.month, d.day))
            if holiday:
                factor *= 1.2
                reasons.append(f"alta domanda ({holiday}): +20%")
            if weekend and lead > last_minute_days and not is_orphan and not holiday:
                factor *= 1.12
                reasons.append("weekend (ven/sab): +12%")
            if not is_orphan and lead > 45 and p.nights >= 7 and not weekend:
                reasons.append("lontano nel tempo: mantieni il prezzo, rivaluta tra 2-3 settimane")
            if not reasons:
                reasons.append("prezzo di riferimento")
            factor = max(factor, 0.6)  # mai oltre −40% complessivo
            price = ref * factor
            if floor:
                if price < floor:
                    reasons.append(f"limitato al prezzo minimo {floor:.0f}")
                price = max(price, floor)
            if cap:
                price = min(price, cap)
            price = float(round(price))
            nights.append(
                NightSuggestion(
                    date=d,
                    weekday=WEEKDAYS_IT[d.weekday()],
                    reference_price=round(ref, 2),
                    suggested_price=price,
                    change_pct=round(100 * (price - ref) / ref, 1) if ref else 0.0,
                    reasons=reasons,
                )
            )

        has_weekend = any(n.weekday in ("ven", "sab") for n in nights)
        if is_orphan:
            gtype, prio = "orphan", "alta"
            min_stay = p.nights
            action = (
                f"Abbassa il soggiorno minimo a {p.nights} nott{'e' if p.nights == 1 else 'i'} "
                f"per queste date e applica i prezzi indicati: sono notti difficili da vendere altrimenti."
            )
        elif is_last_minute:
            gtype, prio = "last_minute", "alta"
            min_stay = 1
            action = "Riduci il prezzo per riempire all'ultimo momento; valuta soggiorno minimo 1 notte."
        elif p.nights >= 7:
            gtype, prio = "long_gap", "media" if days_to_start <= 30 else "bassa"
            min_stay = None
            action = (
                "Periodo lungo libero: tieni il prezzo, valuta un'offerta 'Tariffa settimanale' "
                "o 'Offerta last minute' in Extranet → Promozioni se resta libero."
            )
        elif has_weekend:
            gtype, prio = "weekend", "media"
            min_stay = 2 if p.nights >= 2 else 1
            action = "Gap con weekend: alza leggermente ven/sab, soggiorno minimo 2 notti se il gap lo consente."
        else:
            gtype, prio = "open", "media" if days_to_start <= 21 else "bassa"
            min_stay = None
            action = "Gap infrasettimanale: applica i prezzi suggeriti, nessun cambio di restrizioni."
        if not after_booked and gtype == "long_gap":
            prio = "bassa"
        gaps.append(GapAction(gap_start=g_start, gap_end=g_end, nights=(g_end - g_start).days, gap_type=gtype,
                              priority=prio, suggested_min_stay=min_stay, nights_detail=nights,
                              action=action))

    order = {"alta": 0, "media": 1, "bassa": 2}
    gaps.sort(key=lambda g: (order[g.priority], g.gap_start))
    md = render_checklist_md(prop, availability, gaps, currency, ref_source)
    return PriceChecklistResult(
        property_id=prop.id,
        property_name=prop.name,
        window_start=availability.start_date,
        window_end=availability.end_date,
        reference_price_source=ref_source,
        currency=currency,
        gaps=gaps,
        checklist_markdown=md,
        warnings=warnings,
    )


def _fmt(d: date) -> str:
    return f"{WEEKDAYS_IT[d.weekday()]} {d.strftime('%d/%m/%Y')}"


def render_checklist_md(prop, availability, gaps: list[GapAction], currency: str, ref_source: str) -> str:
    sym = "€" if currency == "EUR" else currency + " "
    lines = [
        f"# Checklist prezzi – {prop.name}",
        f"Finestra: {availability.start_date:%d/%m/%Y} → {availability.end_date:%d/%m/%Y} "
        f"· occupazione {availability.occupancy_pct}% · {availability.free_nights} notti libere",
        f"Riferimento prezzi: {ref_source}",
        "",
        "> Booking.com non consente modifiche prezzi via API agli host senza Channel Manager:",
        "> applica manualmente da **Extranet → Tariffe e disponibilità → Calendario**",
        "> (seleziona le date → *Modifica prezzo* / *Soggiorno minimo* → **Salva**).",
        "",
    ]
    if not gaps:
        lines.append("✅ Nessuna notte libera nella finestra: niente da fare.")
        return "\n".join(lines)
    for prio in ("alta", "media", "bassa"):
        group = [g for g in gaps if g.priority == prio]
        if not group:
            continue
        lines.append(f"## Priorità {prio.upper()}")
        for g in group:
            last = g.gap_end - timedelta(days=1)
            label = {"orphan": "Notti orfane", "last_minute": "Last minute", "weekend": "Weekend",
                     "long_gap": "Periodo lungo", "open": "Notti libere"}[g.gap_type]
            lines.append(
                f"- [ ] **{label}: {_fmt(g.gap_start)} → {_fmt(last)}** ({g.nights} n.)"
                + (f" · soggiorno minimo → **{g.suggested_min_stay}**" if g.suggested_min_stay else "")
            )
            lines.append(f"  - {g.action}")
            show = g.nights_detail if len(g.nights_detail) <= 10 else g.nights_detail[:10]
            for n in show:
                lines.append(
                    f"  - [ ] {_fmt(n.date)}: {sym}{n.suggested_price:.0f} "
                    f"(rif. {sym}{n.reference_price:.0f}, {n.change_pct:+.0f}%) – {'; '.join(n.reasons)}"
                )
            if len(g.nights_detail) > 10:
                lines.append(f"  - … altre {len(g.nights_detail) - 10} notti con stessa logica (vedi dati strutturati)")
        lines.append("")
    lines.append("Dopo aver salvato in Extranet, ricontrolla tra 2-3 giorni: se le notti restano invendute, ripeti l'analisi.")
    return "\n".join(lines)
