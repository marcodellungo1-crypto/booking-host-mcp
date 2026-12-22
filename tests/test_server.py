"""Test end-to-end: avvia server.py come processo MCP stdio e chiama i tool,
come farebbe Claude Desktop. Più test unitari sul parsing CSV/iCal.

    .venv/bin/python -m pytest -q
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from booking_mcp.sources.csv_source import normalize_status, parse_date, parse_money  # noqa: E402
from booking_mcp.sources.ical_source import parse_ics  # noqa: E402

TOOLS = {"list_properties", "get_availability_calendar", "search_reservations",
         "calculate_revenue_stats", "draft_guest_message", "prepare_price_checklist"}


async def _session_run(env: dict, calls):
    params = StdioServerParameters(
        command=sys.executable, args=[str(ROOT / "server.py")],
        env={**os.environ, **env}, cwd="/",  # cwd diversa: come Claude Desktop
    )
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            return await calls(s)


def _json(res):
    assert not res.isError, res.content[0].text
    return res.structuredContent or json.loads(res.content[0].text)


def run(env, calls):
    return asyncio.run(_session_run(env, calls))


# ------------------------------------------------------------------ unit tests
def test_parse_money_formats():
    assert parse_money("1.234,56 EUR") == (1234.56, "EUR")
    assert parse_money("450.00 EUR") == (450.0, "EUR")
    assert parse_money("€ 450,50")[0] == 450.5
    assert parse_money("1,234.50")[0] == 1234.5
    assert parse_money("1.234")[0] == 1234.0
    assert parse_money("")[0] is None


def test_parse_date_formats():
    assert parse_date("2026-07-12 14:33:00") == date(2026, 7, 12)
    assert parse_date("12/07/2026") == date(2026, 7, 12)
    assert parse_date("12 lug 2026") == date(2026, 7, 12)
    assert parse_date("July 12, 2026") == date(2026, 7, 12)


def test_status():
    assert normalize_status("cancelled_by_guest") == "cancelled"
    assert normalize_status("Cancellata") == "cancelled"
    assert normalize_status("no_show") == "no_show"
    assert normalize_status("ok") == "confirmed"


def test_parse_ics():
    ics = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Booking.com//EN\r\n"
        "BEGIN:VEVENT\r\nDTSTART;VALUE=DATE:20270105\r\nDTEND;VALUE=DATE:20270108\r\n"
        "UID:abc@booking.com\r\nSUMMARY:CLOSED - Not available\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    b = parse_ics(ics)
    assert len(b) == 1 and b[0].start == date(2027, 1, 5) and b[0].nights == 3


# ------------------------------------------------------------------ e2e MOCK
def test_mock_mode_all_tools(tmp_path):
    env = {"DATA_SOURCE": "mock", "BOOKING_MCP_ENV_FILE": str(tmp_path / "none.env"),
           "PROPERTIES": "", "EXPORTS_DIR": str(tmp_path)}
    today = date.today()

    async def calls(s):
        tools = {t.name for t in (await s.list_tools()).tools}
        assert TOOLS <= tools
        props = _json(await s.call_tool("list_properties", {}))
        assert props["mode"] == "mock" and len(props["properties"]) == 2
        pid = props["properties"][0]["id"]

        av = _json(await s.call_tool("get_availability_calendar", {
            "property_id": pid, "start_date": str(today), "end_date": str(today + timedelta(days=60))}))
        assert av["total_nights"] == 60 and av["occupied_nights"] + av["free_nights"] == 60

        bad = await s.call_tool("get_availability_calendar", {
            "property_id": pid, "start_date": str(today), "end_date": str(today)})
        assert bad.isError and "end_date" in bad.content[0].text

        found = _json(await s.call_tool("search_reservations", {"property_id": pid, "status": "confirmed", "limit": 5}))
        assert found["returned"] == 5
        rid = found["reservations"][-1]["reservation_id"]

        rev = _json(await s.call_tool("calculate_revenue_stats", {
            "start_date": str(today.replace(day=1) - timedelta(days=300)), "end_date": str(today), "group_by": "month"}))
        assert rev["totals"]["gross_revenue"] > 0 and rev["totals"]["adr"] > 0
        assert abs(rev["totals"]["net_revenue"] - (rev["totals"]["gross_revenue"] - rev["totals"]["commission"])) < 0.05

        msg = _json(await s.call_tool("draft_guest_message", {"message_type": "checkin_instructions", "reservation_id": rid}))
        assert {d["language"] for d in msg["drafts"]} == {"it", "en"}
        assert "WiFi" in msg["drafts"][0]["body"]

        chk = _json(await s.call_tool("prepare_price_checklist", {"property_id": pid, "days_ahead": 90}))
        assert "Extranet" in chk["checklist_markdown"]
        for g in chk["gaps"]:
            for n in g["nights_detail"]:
                assert n["suggested_price"] >= 75 or pid != "casa_mare"
        return chk

    run(env, calls)


# ------------------------------------------------------------- e2e CSV + iCal
def test_real_mode_csv_and_ical(tmp_path):
    exports = tmp_path / "exports"
    exports.mkdir()
    sample = (ROOT / "data/exports/_ESEMPIO_export_prenotazioni_booking.csv").read_text(encoding="utf-8")
    (exports / "casa_mare_2026.csv").write_text(sample, encoding="utf-8")
    ics = tmp_path / "casa.ics"
    ics.write_text(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Booking.com//EN\r\n"
        "BEGIN:VEVENT\r\nDTSTART;VALUE=DATE:20270115\r\nDTEND;VALUE=DATE:20270118\r\nUID:1@b\r\nSUMMARY:CLOSED - Not available\r\nEND:VEVENT\r\n"
        "BEGIN:VEVENT\r\nDTSTART;VALUE=DATE:20270120\r\nDTEND;VALUE=DATE:20270121\r\nUID:2@b\r\nSUMMARY:CLOSED - Not available\r\nEND:VEVENT\r\n"
        "BEGIN:VEVENT\r\nDTSTART;VALUE=DATE:20270123\r\nDTEND;VALUE=DATE:20270126\r\nUID:3@b\r\nSUMMARY:CLOSED - Not available\r\nEND:VEVENT\r\n"
        "END:VCALENDAR\r\n", encoding="utf-8")
    env = {"DATA_SOURCE": "auto", "BOOKING_MCP_ENV_FILE": str(tmp_path / "none.env"),
           "EXPORTS_DIR": str(exports), "PROPERTIES": "casa_mare",
           "PROPERTY_CASA_MARE_NAME": "Casa Vista Mare", "PROPERTY_CASA_MARE_ICAL_URLS": str(ics),
           "PROPERTY_CASA_MARE_BASE_PRICE": "100", "PROPERTY_CASA_MARE_MIN_PRICE": "60"}

    async def calls(s):
        props = _json(await s.call_tool("list_properties", {}))
        assert props["mode"] == "real"
        p = props["properties"][0]
        assert p["csv_reservations"] == 12 and p["ical_status"][0]["ok"] and p["ical_status"][0]["events"] == 3

        av = _json(await s.call_tool("get_availability_calendar", {
            "property_id": "casa_mare", "start_date": "2027-01-15", "end_date": "2027-01-27"}))
        assert av["source"] == "ical" and av["occupied_nights"] == 7
        free = [x for x in av["periods"] if x["status"] == "free"]
        assert [(f["start"], f["nights"]) for f in free] == [("2027-01-18", 2), ("2027-01-21", 2), ("2027-01-26", 1)]

        found = _json(await s.call_tool("search_reservations", {"guest_name": "muller"}))
        assert found["total_matches"] == 1 and found["reservations"][0]["price"] == 812.5

        canc = _json(await s.call_tool("search_reservations", {"status": "cancelled"}))
        assert canc["total_matches"] == 1

        rev = _json(await s.call_tool("calculate_revenue_stats", {
            "property_id": "casa_mare", "start_date": "2026-10-01", "end_date": "2026-11-01"}))
        oct_ = rev["buckets"][0]
        assert oct_["nights_sold"] == 13 and oct_["gross_revenue"] == 1532.5
        assert oct_["commission"] == 229.88 and oct_["cancellations"] == 1
        assert oct_["adr"] == round(1532.5 / 13, 2)

        msg = _json(await s.call_tool("draft_guest_message", {
            "message_type": "review_request", "guest_name": "Giulia", "language": "it"}))
        assert msg["drafts"][0]["body"].startswith("Ciao Giulia")

        chk = _json(await s.call_tool("prepare_price_checklist", {
            "property_id": "casa_mare", "start_date": str(date.today()), "days_ahead": 60}))
        return chk

    chk = run(env, calls)
    if date.today() <= date(2027, 1, 18):
        orphan = [g for g in chk["gaps"] if g["gap_type"] == "orphan"]
        assert any(g["gap_start"] == "2027-01-21" and g["suggested_min_stay"] == 2 for g in orphan)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
