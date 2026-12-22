"""Modelli Pydantic: dati di dominio, input validati e output dei tool."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ReservationStatus = Literal["confirmed", "cancelled", "no_show"]
MessageType = Literal["checkin_instructions", "welcome", "checkout_reminder", "review_request"]
Language = Literal["it", "en", "both"]
GroupBy = Literal["month", "year"]


# --------------------------------------------------------------------------- dominio


class CalendarBlock(BaseModel):
    """Intervallo occupato. `end` è ESCLUSIVO (giorno di check-out), come in iCal."""

    start: date
    end: date
    summary: str = ""
    uid: str | None = None
    source: str = "ical"

    @property
    def nights(self) -> int:
        return (self.end - self.start).days


class Reservation(BaseModel):
    model_config = ConfigDict(extra="ignore")

    reservation_id: str
    property_id: str | None = None
    property_label: str | None = None
    guest_name: str
    booker_name: str | None = None
    check_in: date
    check_out: date
    status: ReservationStatus = "confirmed"
    raw_status: str | None = None
    guests: int | None = None
    adults: int | None = None
    children: int | None = None
    price: float | None = Field(None, description="Importo lordo della prenotazione")
    commission_amount: float | None = None
    commission_pct: float | None = None
    currency: str = "EUR"
    booked_on: date | None = None
    payment_status: str | None = None
    payment_method: str | None = None
    booker_country: str | None = None
    unit_type: str | None = None
    remarks: str | None = None
    phone: str | None = None
    source: str = "csv"
    source_file: str | None = None

    @property
    def nights(self) -> int:
        return max(0, (self.check_out - self.check_in).days)

    @model_validator(mode="after")
    def _check_dates(self) -> "Reservation":
        if self.check_out <= self.check_in:
            # export corrotti: forza almeno una notte invece di scartare la riga
            self.check_out = self.check_in + timedelta(days=1)
        return self


# --------------------------------------------------------------------------- input


class DateRangeInput(BaseModel):
    start_date: date
    end_date: date

    @model_validator(mode="after")
    def _order(self):
        if self.end_date <= self.start_date:
            raise ValueError("end_date deve essere successiva a start_date")
        if (self.end_date - self.start_date).days > 731:
            raise ValueError("Intervallo massimo: 2 anni")
        return self


class AvailabilityInput(DateRangeInput):
    property_id: str = Field(min_length=1)


class ReservationSearchInput(BaseModel):
    property_id: str | None = None
    guest_name: str | None = Field(None, min_length=2)
    reservation_id: str | None = None
    check_in_from: date | None = None
    check_in_to: date | None = None
    check_out_from: date | None = None
    check_out_to: date | None = None
    status: ReservationStatus | Literal["all"] = "all"
    limit: int = Field(50, ge=1, le=500)

    @model_validator(mode="after")
    def _ranges(self):
        for a, b, label in [
            (self.check_in_from, self.check_in_to, "check_in"),
            (self.check_out_from, self.check_out_to, "check_out"),
        ]:
            if a and b and b < a:
                raise ValueError(f"{label}_to deve essere >= {label}_from")
        return self


class RevenueInput(DateRangeInput):
    property_id: str | None = None
    group_by: GroupBy = "month"
    include_no_show: bool = False


class MessageInput(BaseModel):
    message_type: MessageType
    reservation_id: str | None = None
    guest_name: str | None = None
    property_id: str | None = None
    language: Language = "both"
    extra_notes: str | None = Field(None, max_length=1000)

    @model_validator(mode="after")
    def _need_key(self):
        if not self.reservation_id and not self.guest_name:
            raise ValueError("Indica reservation_id oppure guest_name")
        return self


class PriceChecklistInput(BaseModel):
    property_id: str = Field(min_length=1)
    start_date: date | None = None
    days_ahead: int = Field(60, ge=7, le=365)
    base_price: float | None = Field(None, gt=0)
    min_price: float | None = Field(None, gt=0)
    max_price: float | None = Field(None, gt=0)
    last_minute_days: int = Field(7, ge=0, le=30)
    orphan_max_nights: int = Field(3, ge=1, le=7)

    @field_validator("start_date")
    @classmethod
    def _not_past(cls, v: date | None) -> date | None:
        if v and v < date.today() - timedelta(days=1):
            raise ValueError("start_date non può essere nel passato")
        return v

    @model_validator(mode="after")
    def _prices(self):
        if self.min_price and self.max_price and self.min_price > self.max_price:
            raise ValueError("min_price non può superare max_price")
        return self


# --------------------------------------------------------------------------- output


class PropertyInfo(BaseModel):
    id: str
    name: str
    data_source: str
    ical_urls: list[str]
    ical_status: list[dict]
    csv_reservations: int
    csv_files: list[str]
    units: int
    base_price: float | None
    last_updated: datetime | None
    warnings: list[str] = []


class PropertyList(BaseModel):
    mode: str
    mode_reason: str
    exports_dir: str
    properties: list[PropertyInfo]


class Period(BaseModel):
    start: date
    end: date = Field(description="Esclusivo: primo giorno NON incluso (giorno di check-out)")
    nights: int
    status: Literal["free", "occupied", "partial"]
    details: list[str] = []


class AvailabilityResult(BaseModel):
    property_id: str
    property_name: str
    start_date: date
    end_date: date
    source: str
    total_nights: int
    occupied_nights: int
    free_nights: int
    occupancy_pct: float
    periods: list[Period]
    free_dates: list[date]
    warnings: list[str] = []


class ReservationView(BaseModel):
    reservation_id: str
    property_id: str | None
    guest_name: str
    check_in: date
    check_out: date
    nights: int
    guests: int | None
    status: ReservationStatus
    raw_status: str | None
    price: float | None
    commission_amount: float | None
    net_estimate: float | None
    currency: str
    booked_on: date | None
    payment_status: str | None
    booker_country: str | None
    remarks: str | None
    source_file: str | None


class ReservationSearchResult(BaseModel):
    total_matches: int
    returned: int
    reservations: list[ReservationView]
    warnings: list[str] = []


class RevenueBucket(BaseModel):
    period: str
    reservations: int = Field(description="Prenotazioni con check-in nel periodo")
    cancellations: int
    cancellation_rate_pct: float
    nights_sold: int
    nights_available: int
    occupancy_pct: float
    gross_revenue: float
    commission: float
    payment_fees: float
    net_revenue: float
    adr: float = Field(description="Average Daily Rate = lordo / notti vendute")
    revpar: float = Field(description="Revenue per available room-night")
    avg_length_of_stay: float


class RevenueResult(BaseModel):
    property_id: str | None
    property_name: str
    start_date: date
    end_date: date
    group_by: GroupBy
    currency: str
    buckets: list[RevenueBucket]
    totals: RevenueBucket
    notes: list[str] = []


class MessageDraft(BaseModel):
    language: Literal["it", "en"]
    subject: str
    body: str


class MessageResult(BaseModel):
    reservation_id: str
    guest_name: str
    property_name: str
    message_type: MessageType
    drafts: list[MessageDraft]
    missing_fields: list[str] = []
    notes: list[str] = []


class NightSuggestion(BaseModel):
    date: date
    weekday: str
    reference_price: float
    suggested_price: float
    change_pct: float
    reasons: list[str]


class GapAction(BaseModel):
    gap_start: date
    gap_end: date
    nights: int
    gap_type: Literal["orphan", "last_minute", "weekend", "long_gap", "open"]
    priority: Literal["alta", "media", "bassa"]
    suggested_min_stay: int | None
    nights_detail: list[NightSuggestion]
    action: str


class PriceChecklistResult(BaseModel):
    property_id: str
    property_name: str
    window_start: date
    window_end: date
    reference_price_source: str
    currency: str
    gaps: list[GapAction]
    checklist_markdown: str
    warnings: list[str] = []
