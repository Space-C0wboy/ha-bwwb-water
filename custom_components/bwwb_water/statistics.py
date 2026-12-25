"""External statistics for the Energy dashboard, one point per bill at its meter-read date."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta, tzinfo

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    statistics_during_period,
)
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify
from homeassistant.util.unit_conversion import VolumeConverter

from .const import CCF_TO_FT3, DOMAIN, NAME, STAT_CONSUMPTION, STAT_COST, STORAGE_VERSION
from .parsers import Bill


async def _async_owns_plain_ids(hass: HomeAssistant, account_number: str) -> bool:
    """Whether this account has the statistic ids without an account number.

    The first account to import takes them, so existing dashboards keep working. The claim outlives
    the config entry: a re-added account gets its history back and another account can't write to it.
    """
    # Entries set up in parallel; without the lock two accounts could both claim the ids.
    async with hass.data.setdefault(f"{DOMAIN}_statistics_lock", asyncio.Lock()):
        store: Store[dict] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.statistics_owner")
        owner = await store.async_load()
        if owner is None:
            owner = {"account_number": account_number}
            await store.async_save(owner)
    return owner["account_number"] == account_number


def _metadata(account_number: str | None) -> tuple[StatisticMetaData, StatisticMetaData]:
    """Consumption and cost metadata; None gives the plain ids."""
    suffix = f"_{slugify(account_number)}" if account_number else ""
    name = f"{NAME} {account_number}" if account_number else NAME
    return (
        StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name=f"{name} consumption",
            source=DOMAIN,
            statistic_id=f"{STAT_CONSUMPTION}{suffix}",
            unit_class=VolumeConverter.UNIT_CLASS,
            unit_of_measurement=UnitOfVolume.CUBIC_FEET,
        ),
        StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name=f"{name} cost",
            source=DOMAIN,
            statistic_id=f"{STAT_COST}{suffix}",
            unit_class=None,
            unit_of_measurement=None,
        ),
    )


def _start(day: date, tz: tzinfo) -> datetime:
    return datetime.combine(day, time.min, tzinfo=tz)


def build_statistics(
    bills: list[Bill],
    tz: tzinfo,
    volume_before: float | None = None,
    money_before: float | None = None,
) -> tuple[list[StatisticData], list[StatisticData]]:
    """Rebuild both series. Same start times every run, so re-imports overwrite.

    `volume_before` and `money_before` are the sums already recorded where the oldest bill starts.
    A series that has one continues from it; one without starts with a zero baseline row.
    """
    if not bills:
        return [], []
    # A re-issued bill shares its meter-read date with the original; keep the newest invoice.
    latest: dict[date, Bill] = {}
    for bill in bills:
        kept = latest.get(bill.present_read_date)
        if kept is None or bill.invoice_date > kept.invoice_date:
            latest[bill.present_read_date] = bill
    ordered = sorted(latest.values(), key=lambda b: b.present_read_date)

    first = ordered[0]
    baseline = _start(first.previous_read_date, tz)
    consumption: list[StatisticData] = []
    cost: list[StatisticData] = []
    if volume_before is None:
        consumption.append(
            StatisticData(start=baseline, state=first.previous_read * CCF_TO_FT3, sum=0.0)
        )
    if money_before is None:
        cost.append(StatisticData(start=baseline, state=0.0, sum=0.0))
    volume_total = volume_before or 0.0
    money_total = money_before or 0.0
    for bill in ordered:
        # Sum the bill's CONS column, not read differences, so a meter swap can't spike.
        volume_total += bill.consumption * CCF_TO_FT3
        bill_cost = bill.water_charges + bill.sewer_charges
        money_total = round(money_total + bill_cost, 2)
        consumption.append(
            StatisticData(
                start=_start(bill.present_read_date, tz),
                state=bill.present_read * CCF_TO_FT3,
                sum=volume_total,
            )
        )
        cost.append(
            StatisticData(
                start=_start(bill.present_read_date, tz), state=round(bill_cost, 2), sum=money_total
            )
        )
    return consumption, cost


async def async_import_bill_statistics(
    hass: HomeAssistant, account_number: str, bills: list[Bill]
) -> None:
    if not bills:
        return
    plain = await _async_owns_plain_ids(hass, account_number)
    consumption_meta, cost_meta = _metadata(None if plain else account_number)
    consumption_id, cost_id = consumption_meta["statistic_id"], cost_meta["statistic_id"]
    tz = dt_util.get_default_time_zone()
    baseline = _start(min(bills, key=lambda b: b.present_read_date).previous_read_date, tz)
    # The portal lists about 12 statements. If the bill cache was lost (entry re-added), older
    # rows are still in the recorder, and restarting from zero would put a negative step after them.
    recorded = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        dt_util.utc_from_timestamp(0),
        baseline + timedelta(seconds=1),  # the end is exclusive
        {consumption_id, cost_id},
        "hour",
        {VolumeConverter.UNIT_CLASS: UnitOfVolume.CUBIC_FEET},
        {"sum"},
    )

    def sum_before(statistic_id: str) -> float | None:
        rows = recorded.get(statistic_id)
        return rows[-1]["sum"] if rows else None

    consumption, cost = build_statistics(bills, tz, sum_before(consumption_id), sum_before(cost_id))
    async_add_external_statistics(hass, consumption_meta, consumption)
    async_add_external_statistics(hass, cost_meta, cost)
