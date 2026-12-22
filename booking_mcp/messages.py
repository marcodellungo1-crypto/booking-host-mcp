"""Bozze messaggi ospiti (IT/EN). Solo bozze: l'invio resta manuale
(Extranet → Messaggi, oppure app Pulse)."""

from __future__ import annotations

from datetime import date

from .config import PropertyConfig
from .models import MessageDraft, Reservation

MONTHS_IT = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio",
             "agosto", "settembre", "ottobre", "novembre", "dicembre"]
DAYS_IT = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]


def fmt_date(d: date, lang: str) -> str:
    if lang == "it":
        return f"{DAYS_IT[d.weekday()]} {d.day} {MONTHS_IT[d.month - 1]} {d.year}"
    return d.strftime("%A, %B ") + str(d.day) + d.strftime(", %Y")


def first_name(full: str) -> str:
    full = full.strip()
    if "," in full:  # "Rossi, Mario"
        return full.split(",", 1)[1].strip().split(" ")[0] or full
    return full.split(" ")[0] if full else "Ospite"


class _Ctx:
    def __init__(self, r: Reservation, p: PropertyConfig, lang: str):
        self.missing: set[str] = set()
        self.r, self.p, self.lang = r, p, lang

    def get(self, field: str, label_it: str, label_en: str) -> str:
        val = getattr(self.p, field, None)
        if val:
            return str(val)
        self.missing.add(field)
        return f"[DA COMPLETARE: {label_it}]" if self.lang == "it" else f"[TO FILL IN: {label_en}]"


def _sign(c: _Ctx) -> str:
    host = c.get("host_name", "nome host", "host name")
    phone = c.p.host_phone
    tail = f"\n{phone}" if phone else ""
    return f"{host}\n{c.p.name}{tail}"


def draft(message_type: str, r: Reservation, p: PropertyConfig, lang: str,
          extra_notes: str | None = None) -> tuple[MessageDraft, set[str]]:
    c = _Ctx(r, p, lang)
    name = first_name(r.guest_name)
    ci, co = fmt_date(r.check_in, lang), fmt_date(r.check_out, lang)
    n = r.nights
    guests = r.guests
    extra = f"\n\n{extra_notes.strip()}" if extra_notes else ""

    if lang == "it":
        g_txt = f" per {guests} ospit{'e' if guests == 1 else 'i'}" if guests else ""
        if message_type == "welcome":
            subject = f"Benvenuto/a, {name}! La tua prenotazione presso {p.name}"
            body = (
                f"Ciao {name},\n\n"
                f"grazie per aver scelto {p.name}! Confermo con piacere la tua prenotazione n. {r.reservation_id}:\n"
                f"• Arrivo: {ci} (dalle {p.checkin_from} alle {p.checkin_until})\n"
                f"• Partenza: {co} (entro le {p.checkout_until})\n"
                f"• {n} nott{'e' if n == 1 else 'i'}{g_txt}\n\n"
                f"Pochi giorni prima dell'arrivo ti invierò le istruzioni dettagliate per il check-in. "
                f"Per organizzarmi al meglio, mi faresti sapere un orario indicativo di arrivo?\n\n"
                f"Per qualsiasi esigenza (culla, parcheggio, consigli sulla zona) scrivimi pure qui."
                f"{extra}\n\nA presto,\n{_sign(c)}"
            )
        elif message_type == "checkin_instructions":
            subject = f"Istruzioni per il check-in – {p.name} ({r.check_in:%d/%m})"
            wifi = f"{c.get('wifi_name', 'nome rete WiFi', 'WiFi name')} / password: {c.get('wifi_password', 'password WiFi', 'WiFi password')}"
            parking = f"\n🚗 Parcheggio: {p.parking_info}" if p.parking_info else ""
            rules = f"\n📋 Regole della casa: {p.house_rules}" if p.house_rules else ""
            body = (
                f"Ciao {name},\n\n"
                f"manca poco al tuo arrivo di {ci}! Ecco tutto ciò che ti serve:\n\n"
                f"📍 Indirizzo: {c.get('address', 'indirizzo completo', 'full address')}\n"
                f"🕒 Check-in: dalle {p.checkin_from} alle {p.checkin_until}\n"
                f"🔑 Accesso: {c.get('checkin_instructions', 'istruzioni accesso / codice keybox', 'access instructions / keybox code')}\n"
                f"📶 WiFi: {wifi}{parking}{rules}\n\n"
                f"Il check-out è previsto {co} entro le {p.checkout_until}.\n"
                f"Se arrivi dopo le {p.checkin_until} avvisami, così ci organizziamo."
                f"{extra}\n\nBuon viaggio!\n{_sign(c)}"
            )
        elif message_type == "checkout_reminder":
            subject = f"Promemoria check-out di domani – {p.name}"
            body = (
                f"Ciao {name},\n\n"
                f"spero che il soggiorno stia andando benissimo! Ti ricordo che il check-out è "
                f"{co} entro le {p.checkout_until}.\n\n"
                f"Prima di uscire:\n"
                f"• lascia le chiavi dove le hai trovate (o come da istruzioni)\n"
                f"• chiudi finestre e spegni luci e climatizzazione\n"
                f"• lascia le stoviglie usate nel lavello o in lavastoviglie\n\n"
                f"Se ti serve un check-out posticipato, scrivimi: verifico volentieri la disponibilità."
                f"{extra}\n\nGrazie ancora,\n{_sign(c)}"
            )
        else:  # review_request
            link = f"\n\n👉 {p.review_link}" if p.review_link else (
                "\n\nRiceverai a breve un'e-mail da Booking.com con il link per lasciare la recensione."
            )
            subject = f"Grazie per il soggiorno presso {p.name}, {name}!"
            body = (
                f"Ciao {name},\n\n"
                f"grazie di cuore per aver soggiornato da noi dal {r.check_in:%d/%m} al {r.check_out:%d/%m}. "
                f"Spero che tutto sia stato all'altezza delle aspettative!\n\n"
                f"Se ti sei trovato/a bene, una tua recensione su Booking.com sarebbe un aiuto prezioso: "
                f"per una piccola struttura come la nostra fa davvero la differenza.{link}\n\n"
                f"Se invece qualcosa non è andato come doveva, scrivimi direttamente: voglio migliorare."
                f"{extra}\n\nSarai sempre il/la benvenuto/a,\n{_sign(c)}"
            )
    else:
        g_txt = f" for {guests} guest{'s' if guests and guests > 1 else ''}" if guests else ""
        if message_type == "welcome":
            subject = f"Welcome, {name}! Your stay at {p.name}"
            body = (
                f"Hi {name},\n\n"
                f"thank you for choosing {p.name}! I'm happy to confirm your booking no. {r.reservation_id}:\n"
                f"• Check-in: {ci} (from {p.checkin_from} to {p.checkin_until})\n"
                f"• Check-out: {co} (by {p.checkout_until})\n"
                f"• {n} night{'s' if n != 1 else ''}{g_txt}\n\n"
                f"A few days before your arrival I'll send you detailed check-in instructions. "
                f"Could you let me know your estimated arrival time?\n\n"
                f"If you need anything (baby cot, parking, local tips) just message me here."
                f"{extra}\n\nSee you soon,\n{_sign(c)}"
            )
        elif message_type == "checkin_instructions":
            subject = f"Check-in instructions – {p.name} ({r.check_in:%d/%m})"
            wifi = f"{c.get('wifi_name', 'nome rete WiFi', 'WiFi name')} / password: {c.get('wifi_password', 'password WiFi', 'WiFi password')}"
            parking = f"\n🚗 Parking: {p.parking_info}" if p.parking_info else ""
            rules = f"\n📋 House rules: {p.house_rules}" if p.house_rules else ""
            body = (
                f"Hi {name},\n\n"
                f"your arrival on {ci} is getting close! Here's everything you need:\n\n"
                f"📍 Address: {c.get('address', 'indirizzo completo', 'full address')}\n"
                f"🕒 Check-in: from {p.checkin_from} to {p.checkin_until}\n"
                f"🔑 Access: {c.get('checkin_instructions', 'istruzioni accesso / codice keybox', 'access instructions / keybox code')}\n"
                f"📶 WiFi: {wifi}{parking}{rules}\n\n"
                f"Check-out is on {co} by {p.checkout_until}.\n"
                f"If you expect to arrive after {p.checkin_until}, please let me know."
                f"{extra}\n\nSafe travels!\n{_sign(c)}"
            )
        elif message_type == "checkout_reminder":
            subject = f"Check-out reminder for tomorrow – {p.name}"
            body = (
                f"Hi {name},\n\n"
                f"I hope you're enjoying your stay! Just a friendly reminder that check-out is on "
                f"{co} by {p.checkout_until}.\n\n"
                f"Before leaving, please:\n"
                f"• leave the keys where you found them (or as instructed)\n"
                f"• close the windows and switch off lights and air conditioning\n"
                f"• leave used dishes in the sink or dishwasher\n\n"
                f"If you'd like a late check-out, let me know and I'll check availability."
                f"{extra}\n\nThanks again,\n{_sign(c)}"
            )
        else:
            link = f"\n\n👉 {p.review_link}" if p.review_link else (
                "\n\nYou'll shortly receive an e-mail from Booking.com with the link to leave your review."
            )
            subject = f"Thank you for staying at {p.name}, {name}!"
            body = (
                f"Hi {name},\n\n"
                f"thank you so much for staying with us from {r.check_in:%d/%m} to {r.check_out:%d/%m}. "
                f"I hope everything met your expectations!\n\n"
                f"If you enjoyed your stay, a review on Booking.com would mean a lot: "
                f"for a small property like ours it really makes a difference.{link}\n\n"
                f"If anything wasn't right, please tell me directly so I can improve."
                f"{extra}\n\nYou're always welcome back,\n{_sign(c)}"
            )
    return MessageDraft(language=lang, subject=subject, body=body), c.missing
