"""External statistics for the Energy dashboard, one point per bill at its meter-read date."""

from __future__ import annotations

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
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import VolumeConverter

from .const import CCF_TO_FT3, DOMAIN, NAME, STAT_CONSUMPTION, STAT_COST
from .parsers import Bill

CONSUMPTION_METADATA = StatisticMetaData(
    mean_type=StatisticMeanType.NONE,
    has_sum=True,
    name=f"{NAME} consumption",
    source=DOMAIN,
    statistic_id=STAT_CONSUMPTION,
    unit_class=VolumeConverter.UNIT_CLASS,
    unit_of_measurement=UnitOfVolume.CUBIC_FEET,
)
COST_METADATA = StatisticMetaData(
    mean_type=StatisticMeanType.NONE,
    has_sum=True,
    name=f"{NAME} cost",
    source=DOMAIN,
    statistic_id=STAT_COST,
    unit_class=None,
    unit_of_measurement=None,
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


async def async_import_bill_statistics(hass: HomeAssistant, bills: list[Bill]) -> None:
    if not bills:
        return
    tz = dt_util.get_default_time_zone()
    baseline = _start(min(bills, key=lambda b: b.present_read_date).previous_read_date, tz)
    # The portal lists about 12 statements. If the bill cache was lost (entry re-added), older
    # rows are still in the recorder, and restarting from zero would put a negative step after them.
    recorded = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        dt_util.utc_from_timestamp(0),
        baseline + timedelta(seconds=1),  # the end is exclusive
        {STAT_CONSUMPTION, STAT_COST},
        "hour",
        {VolumeConverter.UNIT_CLASS: UnitOfVolume.CUBIC_FEET},
        {"sum"},
    )

    def sum_before(statistic_id: str) -> float | None:
        rows = recorded.get(statistic_id)
        return rows[-1]["sum"] if rows else None

    consumption, cost = build_statistics(
        bills, tz, sum_before(STAT_CONSUMPTION), sum_before(STAT_COST)
    )
    async_add_external_statistics(hass, CONSUMPTION_METADATA, consumption)
    async_add_external_statistics(hass, COST_METADATA, cost)
