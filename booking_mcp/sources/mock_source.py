"""Fonte MOCK: dataset fittizio ma realistico, generato in modo deterministico
rispetto alla data odierna (12 mesi passati + 4 mesi futuri), così tutti i tool
sono testabili subito senza iCal né CSV.
"""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta

from ..config import PropertyConfig
from ..models import CalendarBlock, Reservation
from .base import DataSource, overlaps

DEMO_PROPERTIES = [
    PropertyConfig(
        id="casa_mare",
        name="Casa Vista Mare (DEMO)",
        ical_urls=[],
        units=1,
        base_price=120.0,
        min_price=75.0,
        max_price=260.0,
        max_guests=4,
        address="Via del Faro 12, 17024 Finale Ligure (SV)",
        city="Finale Ligure",
        checkin_from="15:00",
        checkin_until="21:00",
        checkout_until="10:00",
        wifi_name="CasaVistaMare_WiFi",
        wifi_password="mare2024!",
        host_name="Giorgio",
        host_phone="+39 333 000 0000",
        checkin_instructions=(
            "Le chiavi sono nella cassetta di sicurezza a sinistra del portone: il codice "
            "ti verrà inviato il giorno dell'arrivo. Appartamento al 2° piano, porta verde."
        ),
        parking_info="Parcheggio pubblico gratuito in Via Brunenghi (200 m).",
        house_rules="Vietato fumare all'interno. Silenzio dalle 23:00 alle 8:00.",
        review_link=None,
    ),
    PropertyConfig(
        id="loft_centro",
        name="Loft Centro Storico (DEMO)",
        ical_urls=[],
        units=1,
        base_price=95.0,
        min_price=60.0,
        max_price=190.0,
        max_guests=2,
        address="Vicolo dei Librai 3, 40125 Bologna (BO)",
        city="Bologna",
        checkin_from="14:00",
        checkin_until="23:00",
        checkout_until="11:00",
        wifi_name="Loft3_Guest",
        wifi_password="tortellini#3",
        host_name="Giorgio",
        host_phone="+39 333 000 0000",
        checkin_instructions=(
            "Self check-in: keybox accanto al citofono interno 3. Codice inviato il giorno "
            "dell'arrivo. Ascensore fino al 4° piano."
        ),
        parking_info="ZTL attiva: usa il parcheggio Riva Reno (10 min a piedi).",
        house_rules="No feste. Raccolta differenziata: istruzioni sul frigorifero.",
    ),
]

FIRST = ["Giulia", "Luca", "Sofia", "Matteo", "Anna", "Thomas", "Emma", "Lukas", "Chloé",
         "James", "Olivia", "Pierre", "Hannah", "Marta", "Javier", "Lucía", "Noah", "Elena",
         "Francesco", "Sarah", "Jan", "Ingrid", "Paolo", "Camille"]
LAST = ["Rossi", "Bianchi", "Müller", "Schmidt", "Dubois", "Smith", "García", "Martin",
        "Ferrari", "Esposito", "Johansson", "Novak", "Brown", "Romano", "Fischer", "Colombo",
        "Lefèvre", "Wilson", "Kowalski", "De Luca"]
COUNTRY = {"Rossi": "it", "Bianchi": "it", "Ferrari": "it", "Esposito": "it", "Romano": "it",
           "Colombo": "it", "De Luca": "it", "Müller": "de", "Schmidt": "de", "Fischer": "de",
           "Dubois": "fr", "Martin": "fr", "Lefèvre": "fr", "Smith": "gb", "Brown": "gb",
           "Wilson": "us", "García": "es", "Johansson": "se", "Novak": "cz", "Kowalski": "pl"}
REMARKS = [None, None, None, "Arrivo previsto verso le 22:00", "Viaggiamo con un cane piccolo",
           "Possibile culla?", "Anniversario di matrimonio", "Arriviamo in auto, serve parcheggio"]


def _season_factor(d: date, city: str | None) -> float:
    m = d.month
    if city == "Finale Ligure":
        return {6: 1.35, 7: 1.7, 8: 1.9, 9: 1.3, 5: 1.1, 4: 1.0, 10: 0.9}.get(m, 0.75)
    return {4: 1.15, 5: 1.2, 9: 1.2, 10: 1.25, 12: 1.1, 8: 0.85, 1: 0.85, 2: 0.9}.get(m, 1.0)


def _demand(d: date, city: str | None) -> float:
    """Probabilità che una notte venga prenotata."""
    f = _season_factor(d, city)
    return max(0.25, min(0.93, 0.35 + 0.33 * (f - 0.75)))


def generate(prop: PropertyConfig, today: date, seed: int = 42) -> list[Reservation]:
    rng = random.Random(f"{seed}-{prop.id}-{today.isoformat()[:7]}")
    base = prop.base_price or 100.0
    start = today - timedelta(days=365)
    end = today + timedelta(days=120)
    d = start
    out: list[Reservation] = []
    n = 1
    while d < end:
        # più lontano nel futuro = meno prenotazioni già confermate (curva di pickup)
        horizon = (d - today).days
        pickup = 1.0 if horizon <= 0 else max(0.2, 1 - horizon / 140)
        if rng.random() > _demand(d, prop.city) * pickup:
            d += timedelta(days=rng.choice([1, 1, 1, 2, 3]))
            continue
        weekend = d.weekday() in (4, 5)
        los = rng.choice([1, 2, 2, 3, 3, 4, 5, 7] if not weekend else [2, 2, 3, 1])
        if prop.city == "Finale Ligure" and d.month in (7, 8):
            los = rng.choice([4, 5, 7, 7, 10])
        co = d + timedelta(days=los)
        nightly = sum(
            base * _season_factor(d + timedelta(days=i), prop.city)
            * (1.15 if (d + timedelta(days=i)).weekday() in (4, 5) else 1.0)
            for i in range(los)
        ) / los
        price = round(nightly * los * rng.uniform(0.92, 1.08) + 35, 2)  # +35 pulizie
        last = rng.choice(LAST)
        first = rng.choice(FIRST)
        r = rng.random()
        status = "cancelled" if r < 0.08 else ("no_show" if r < 0.095 else "confirmed")
        raw = {"cancelled": "cancelled_by_guest", "no_show": "no_show", "confirmed": "ok"}[status]
        commission_pct = 15.0
        adults = rng.choice([1, 2, 2, 2, 3, 4])
        adults = min(adults, prop.max_guests or 4)
        children = 0 if adults >= (prop.max_guests or 4) else rng.choice([0, 0, 0, 1])
        booked = d - timedelta(days=rng.randint(2, 120))
        out.append(
            Reservation(
                reservation_id=str(n),
                property_id=prop.id,
                property_label=prop.name,
                guest_name=f"{first} {last}",
                booker_name=f"{first} {last}",
                check_in=d,
                check_out=co,
                status=status,
                raw_status=raw,
                guests=adults + children,
                adults=adults,
                children=children,
                price=price,
                commission_pct=commission_pct,
                commission_amount=round(price * commission_pct / 100, 2) if status != "cancelled" else 0.0,
                currency="EUR",
                booked_on=min(booked, today),
                payment_status=rng.choice(["Pagato online", "Da pagare in struttura", "Pagato online"]),
                payment_method=rng.choice(["Payments by Booking.com", "Carta di credito", "Contanti"]),
                booker_country=COUNTRY.get(last, "it"),
                unit_type="Appartamento con Vista Mare" if prop.id == "casa_mare" else "Loft Deluxe",
                remarks=rng.choice(REMARKS),
                source="mock",
                source_file="MOCK",
            )
        )
        n += 1
        # le cancellazioni liberano le date: non avanzare oltre il soggiorno
        d = co if status != "cancelled" else d + timedelta(days=1)
        if status != "cancelled":
            d += timedelta(days=rng.choice([0, 0, 0, 1, 1, 2, 3]))
    # ID stabili tra un'esecuzione e l'altra (hash() di Python è randomizzato)
    for i, res in enumerate(out, start=1):
        res.reservation_id = f"{4 if prop.id == 'casa_mare' else 5}{(today.year % 100):02d}{i:06d}"
    return out


class MockSource(DataSource):
    name = "mock"

    def __init__(self, properties: list[PropertyConfig] | None = None):
        self.properties = properties or DEMO_PROPERTIES
        self._cache: dict[tuple[str, date], list[Reservation]] = {}
        self.generated_at = datetime.now()

    def _data(self, prop: PropertyConfig) -> list[Reservation]:
        key = (prop.id, date.today())
        if key not in self._cache:
            self._cache[key] = generate(prop, date.today())
        return self._cache[key]

    def get_reservations(self, prop: PropertyConfig | None = None) -> list[Reservation]:
        props = [prop] if prop else self.properties
        return [r for p in props for r in self._data(p)]

    def get_blocks(self, prop: PropertyConfig, start: date, end: date) -> list[CalendarBlock]:
        blocks = [
            CalendarBlock(start=r.check_in, end=r.check_out, summary="CLOSED - Not available",
                          uid=f"{r.reservation_id}@mock", source="mock")
            for r in self._data(prop)
            if r.status == "confirmed" and overlaps(r.check_in, r.check_out, start, end)
        ]
        return sorted(blocks, key=lambda b: b.start)

    def last_updated(self, prop: PropertyConfig) -> datetime | None:
        return self.generated_at
