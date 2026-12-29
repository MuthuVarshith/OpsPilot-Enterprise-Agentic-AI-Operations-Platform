"""Shipping prices and delivery dates."""

from dateutil.relativedelta import relativedelta

ZONES = {"DE": 490, "AT": 690, "CH": 990, "FR": 890}
REST_OF_WORLD = 1990
WORKING_DAYS = {"standard": 3, "express": 1}


def shipping_price(country):
    """The price in cents for one parcel."""
    return ZONES[country.upper()]


def delivery_date(ordered_on, method="standard"):
    """Counts working days, so nothing is delivered on a Saturday or Sunday."""
    day, left = ordered_on, WORKING_DAYS[method]
    while left:
        day += relativedelta(days=1)
        if day.weekday() < 5:
            left -= 1
    return day
