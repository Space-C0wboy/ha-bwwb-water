"""Tests for external statistics building/import."""

import asyncio
from dataclasses import replace
from datetime import date, datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.helpers.storage import Store
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.bwwb_water.parsers import current_bills
from custom_components.bwwb_water.statistics import (
    async_import_bill_statistics,
    build_statistics,
)

from .common import BILLS, make_bill

TZ = ZoneInfo("America/Chicago")
ACCOUNT = "999900001111"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    yield


def midnight(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=TZ)


def test_consumption_rows_baseline_and_running_sum():
    consumption, _ = build_statistics(list(BILLS.values())[::-1], TZ)  # unsorted input
    assert [(r["start"], r["state"], r["sum"]) for r in consumption] == [
        (midnight(date(2026, 6, 3)), 92500, 0.0),  # baseline: oldest bill's previous read
        (midnight(date(2026, 7, 2)), 93000, 500.0),
        (midnight(date(2026, 8, 4)), 93500, 1000.0),
        (midnight(date(2026, 9, 2)), 93900, 1400.0),
    ]


def test_cost_rows_sum_water_plus_sewer():
    _, cost = build_statistics(list(BILLS.values()), TZ)
    assert [(r["start"], r["sum"]) for r in cost] == [
        (midnight(date(2026, 6, 3)), 0.0),
        (midnight(date(2026, 7, 2)), 99.99),
        (midnight(date(2026, 8, 4)), 199.98),
        (midnight(date(2026, 9, 2)), 299.97),
    ]


def test_sum_uses_cons_not_read_difference():
    bills = [
        make_bill(date(2026, 7, 2), 930, 5),
        make_bill(date(2026, 8, 4), 3, 3),
    ]  # meter swapped
    consumption, _ = build_statistics(bills, TZ)
    assert [r["sum"] for r in consumption] == [0.0, 500.0, 800.0]


def test_build_is_deterministic():
    assert build_statistics(list(BILLS.values()), TZ) == build_statistics(list(BILLS.values()), TZ)


async def test_import_calls_recorder(hass):
    with patch("custom_components.bwwb_water.statistics.async_add_external_statistics") as add:
        await async_import_bill_statistics(hass, ACCOUNT, list(BILLS.values()))
    assert [c.args[1]["statistic_id"] for c in add.call_args_list] == [
        "bwwb_water:water_consumption",
        "bwwb_water:water_cost",
    ]
    assert len(add.call_args_list[0].args[2]) == 4


def test_build_empty():
    assert build_statistics([], TZ) == ([], [])


async def test_import_empty_does_nothing(hass):
    with patch("custom_components.bwwb_water.statistics.async_add_external_statistics") as add:
        await async_import_bill_statistics(hass, ACCOUNT, [])
    assert add.call_count == 0


def test_reissued_bill_keeps_latest_invoice():
    original = make_bill(date(2026, 9, 2), 939, 4)
    reissued = replace(original, invoice_date=date(2026, 9, 10), water_charges=40.00)
    for bills in ([original, reissued], [reissued, original]):
        consumption, cost = build_statistics(current_bills([BILLS[date(2026, 8, 4)], *bills]), TZ)
        assert [r["sum"] for r in consumption] == [0.0, 500.0, 900.0]
        assert cost[-1]["state"] == round(40.00 + 56.02, 2)


@pytest.mark.parametrize("cached", [12, 14])
async def test_reimport_continues_recorded_sums(recorder_mock, hass, cached):
    """Neither a lost cache (12 of 14 bills left) nor a plain restart may change the history."""
    reads = [date(2025 + m // 12, m % 12 + 1, 2) for m in range(15)]
    bills = [
        replace(make_bill(day, 900 + 5 * i, 5), previous_read_date=reads[i - 1])
        for i, day in enumerate(reads)
        if i
    ]

    async def recorded():
        await async_wait_recording_done(hass)
        stats = await recorder_mock.async_add_executor_job(
            statistics_during_period,
            hass,
            midnight(reads[0]),
            None,
            {"bwwb_water:water_consumption", "bwwb_water:water_cost"},
            "hour",
            None,
            {"state", "sum"},
        )
        return stats["bwwb_water:water_consumption"], stats["bwwb_water:water_cost"]

    await async_import_bill_statistics(hass, ACCOUNT, bills)
    before = await recorded()
    assert [r["sum"] for r in before[0]] == [500.0 * i for i in range(15)]
    assert before[1][-1]["sum"] == pytest.approx(14 * 99.99)

    await async_import_bill_statistics(hass, ACCOUNT, bills[-cached:])
    assert await recorded() == before


async def test_second_account_gets_its_own_statistics(hass):
    """The first account keeps the plain ids, also when it is imported again later."""
    bills = list(BILLS.values())

    async def imported(account):
        with patch("custom_components.bwwb_water.statistics.async_add_external_statistics") as add:
            await async_import_bill_statistics(hass, account, bills)
        return [(c.args[1]["statistic_id"], c.args[1]["name"]) for c in add.call_args_list]

    plain = [
        ("bwwb_water:water_consumption", "Central Alabama Water consumption"),
        ("bwwb_water:water_cost", "Central Alabama Water cost"),
    ]
    assert await imported(ACCOUNT) == plain
    assert await imported("222") == [
        ("bwwb_water:water_consumption_222", "Central Alabama Water 222 consumption"),
        ("bwwb_water:water_cost_222", "Central Alabama Water 222 cost"),
    ]
    assert await imported(ACCOUNT) == plain


async def test_accounts_set_up_together_keep_separate_sums(recorder_mock, hass):
    other = [replace(b, consumption=b.consumption * 10) for b in BILLS.values()]
    load = Store.async_load

    async def slow_load(store):
        data = await load(store)
        await asyncio.sleep(0)  # a real disk read lets the other entry run here
        return data

    with patch.object(Store, "async_load", slow_load):
        await asyncio.gather(
            async_import_bill_statistics(hass, "111", list(BILLS.values())),
            async_import_bill_statistics(hass, "222", other),
        )
    await async_wait_recording_done(hass)
    stats = await recorder_mock.async_add_executor_job(
        statistics_during_period,
        hass,
        midnight(date(2026, 6, 1)),
        None,
        {"bwwb_water:water_consumption", "bwwb_water:water_consumption_222"},
        "hour",
        None,
        {"sum"},
    )
    assert {k: [r["sum"] for r in v] for k, v in stats.items()} == {
        "bwwb_water:water_consumption": [0.0, 500.0, 1000.0, 1400.0],
        "bwwb_water:water_consumption_222": [0.0, 5000.0, 10000.0, 14000.0],
    }
