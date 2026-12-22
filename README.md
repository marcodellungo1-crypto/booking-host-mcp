# Booking Host MCP

Server **MCP locale** (Python, `FastMCP`) per host che gestiscono le strutture **direttamente
dall'Extranet di Booking.com**, senza Channel Manager. Booking.com non offre API agli host
diretti, quindi il server combina tre fonti sicure e di sola lettura:

| Fonte | Cosa fornisce | Da dove |
|---|---|---|
| `ICAL` | Date occupate/libere in tempo reale | Extranet → *Tariffe e disponibilità* → *Sincronizza calendari* → **Esporta** |
| `CSV_EXPORT` | Ospiti, importi, commissioni, persone, stato/cancellazioni | Extranet → *Prenotazioni* → **Scarica** (CSV o XLSX) in `data/exports/` |
| `MOCK` | Dati DEMO realistici (2 strutture, 12 mesi passati + 4 futuri) | Si attiva da solo se non hai ancora iCal né CSV |

Nessun tool scrive su Booking.com: produce **analisi, bozze e checklist** che applichi a mano.

## Tool

| Tool | Cosa fa |
|---|---|
| `list_properties` | Strutture configurate, feed iCal (URL mascherato) e loro stato, n° prenotazioni CSV, ultimo aggiornamento, modalità dati (reale/DEMO) |
| `get_availability_calendar` | Periodi liberi/occupati in un intervallo, % occupazione, elenco notti libere |
| `search_reservations` | Filtra per ospite (parziale, senza accenti), n° prenotazione, date check-in/out, stato |
| `calculate_revenue_stats` | Lordo, commissioni, netto stimato, occupazione, ADR, RevPAR, durata media, % cancellazioni per mese/anno |
| `draft_guest_message` | Bozze IT/EN: benvenuto, istruzioni check-in, promemoria check-out, richiesta recensione |
| `prepare_price_checklist` | Trova notti orfane, last minute, weekend, festività, periodi lunghi liberi → prezzi e soggiorno minimo suggeriti, come checklist da spuntare in Extranet |

Tutti gli input sono validati con Pydantic (date coerenti, limiti numerici, campi obbligatori);
gli errori vengono restituiti a Claude con un messaggio chiaro in italiano.

## Installazione

Requisiti: Python ≥ 3.10.

```bash
cd booking-host-mcp
python3 -m venv .venv
```

macOS / Linux:

```bash
.venv/bin/pip install -r requirements.txt
```

Windows (PowerShell):

```powershell
.venv\Scripts\pip install -r requirements.txt
```

> `FastMCP` è incluso in `mcp` 1.x. In `mcp` 2.x è stato rinominato `MCPServer`: per questo la
> dipendenza è fissata a `mcp>=1.20,<2`.

Verifica (avvia il server come farebbe Claude Desktop ed esercita tutti i tool):

```bash
.venv/bin/python -m pytest -q
```

Debug interattivo con MCP Inspector:

```bash
.venv/bin/mcp dev server.py
```

## Configurazione

1. Copia `.env.example` in `.env` e compila le tue strutture (`PROPERTIES=...` + variabili `PROPERTY_<ID>_*`).
2. **iCal**: incolla in `PROPERTY_<ID>_ICAL_URLS` il link "Esporta calendario" dell'Extranet.
   Più unità/tipologie → più URL separati da virgola (e imposta `PROPERTY_<ID>_UNITS`).
   Sono accettati anche percorsi a file `.ics` locali.
3. **CSV/XLSX**: scarica l'elenco prenotazioni dall'Extranet e salvalo in `data/exports/`.
   - Colonne riconosciute in **italiano e inglese** (es. *Numero di prenotazione / Book number*,
     *Arrivo / Check-in*, *Prezzo / Price*, *Importo commissione / Commission amount*, *Stato / Status*…).
   - Importi tipo `1.234,56 EUR`, `€ 450,00`, `450.00 EUR`; date `2026-07-12`, `12/07/2026`, `12 lug 2026`.
   - Più file possono sovrapporsi: le prenotazioni con lo stesso numero vengono deduplicate (vince il file più recente).
   - Con più strutture, metti l'ID nel nome file (es. `casa_mare_2026.csv`) o usa `PROPERTY_<ID>_CSV_MATCH`.
   - Il vecchio formato `.xls` non è supportato: aprilo e salvalo come `.xlsx` o `.csv`.
4. Il file `data/exports/_ESEMPIO_export_prenotazioni_booking.csv` mostra il formato atteso. I file che
   iniziano con `_` sono ignorati, quindi non "sporca" i tuoi dati. Per provarlo, rinominalo senza `_`
   o imposta `INCLUDE_SAMPLE_FILES=true`.

Modalità (`DATA_SOURCE`): `auto` (default) passa ai dati reali appena trova un URL iCal o un file
in `data/exports/`; `mock` forza i DEMO; `real` forza i dati reali. Modifiche a `.env` e nuovi file
vengono rilevati **senza riavviare** Claude Desktop.

### Logica dei calcoli

- **Disponibilità**: fonte di verità = iCal. Senza iCal si usano le prenotazioni *confermate* dei CSV.
  Nei periodi `end` è esclusivo (giorno di check-out), come in iCal.
- **Incassi**: il prezzo di ogni soggiorno è ripartito per notte, quindi un soggiorno a cavallo di due
  mesi conta in entrambi. Prenotazioni e cancellazioni sono contate per mese di check-in.
  Netto = lordo − commissione (dal CSV o `DEFAULT_COMMISSION_PCT`) − costi pagamento (`PAYMENT_FEE_PCT`).
  Tasse, cedolare secca e imposta di soggiorno sono escluse.
- **Checklist prezzi**: prezzo di riferimento = `BASE_PRICE` modulato dalla stagionalità dell'ADR
  storico (se ci sono CSV). Notte orfana singola −25%, 2 notti −15%, 3 notti −10% e soggiorno
  minimo pari al buco; last minute −12% (−20% entro 2 giorni); ven/sab +12%; festività/ponti +20%.
  Lo sconto complessivo è al massimo −40% e il prezzo resta sempre tra `MIN_PRICE` e `MAX_PRICE`.

## Collegamento a Claude Desktop

Apri il file di configurazione di Claude Desktop (*Impostazioni → Sviluppatore → Modifica config*):

- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`

Aggiungi (con **percorsi assoluti**):

macOS / Linux:

```json
{
  "mcpServers": {
    "booking-host": {
      "command": "/Users/TUO_UTENTE/booking-host-mcp/.venv/bin/python",
      "args": ["/Users/TUO_UTENTE/booking-host-mcp/server.py"]
    }
  }
}
```

Windows (nota le doppie barre rovesciate):

```json
{
  "mcpServers": {
    "booking-host": {
      "command": "C:\\Users\\TUO_UTENTE\\booking-host-mcp\\.venv\\Scripts\\python.exe",
      "args": ["C:\\Users\\TUO_UTENTE\\booking-host-mcp\\server.py"]
    }
  }
}
```

Riavvia Claude Desktop. Prova a chiedere:

- «Quali strutture ho configurato?»
- «Quali notti sono libere a Casa Vista Mare nei prossimi 30 giorni?»
- «Trova la prenotazione di Müller» / «Mostrami le cancellazioni di ottobre»
- «Quanto ho incassato netto nel 2026, mese per mese? Qual è l'ADR?»
- «Prepara le istruzioni di check-in in inglese per la prossima prenotazione»
- «Prepara la checklist prezzi per i prossimi 60 giorni»

## Struttura del progetto

```
server.py                    # FastMCP: definizione dei 6 tool (stdio)
booking_mcp/
  config.py                  # lettura .env (sempre dalla cartella del progetto)
  models.py                  # modelli Pydantic (dominio, input validati, output)
  analytics.py               # disponibilità, KPI incassi, checklist prezzi
  messages.py                # template messaggi IT/EN
  sources/
    __init__.py              # BookingDataSource: astrazione ICAL + CSV + MOCK
    ical_source.py           # download/parsing .ics con cache
    csv_source.py            # parsing export Extranet (CSV/XLSX, IT/EN)
    mock_source.py           # dataset DEMO deterministico
data/exports/                # metti qui i tuoi export (esempio incluso)
tests/test_server.py         # test unitari + end-to-end via client MCP stdio
```

## Privacy e sicurezza

- Tutto gira in locale: gli unici accessi di rete sono i download dei tuoi feed iCal.
- Gli URL iCal contengono un token segreto: nei risultati vengono mostrati mascherati.
- Gli export contengono dati personali degli ospiti: `.gitignore` esclude `.env` e `data/exports/*`.
