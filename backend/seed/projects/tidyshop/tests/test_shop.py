from datetime import date

import pytest
from tidyshop.catalogue import page
from tidyshop.pricing import order_total, subtotal
from tidyshop.reviews import average_rating, product_card
from tidyshop.shipping import delivery_date, shipping_price


def test_subtotal():
    assert subtotal([(1250, 2), (500, 1)]) == 3000


def test_small_order_has_no_discount():
    assert order_total([(2500, 2)]) == 5000


def test_large_order_gets_the_bulk_discount():
    assert order_total([(5000, 4)]) == 18_000


def test_the_better_discount_wins():
    assert order_total([(5000, 4)], coupon_percent=25) == 15_000


def test_average_rating():
    assert average_rating([5, 4, 4]) == 4.3


def test_product_card():
    assert product_card("Teapot", [5, 5])["reviews"] == 2


@pytest.mark.parametrize(("country", "price"), [("DE", 490), ("ch", 990)])
def test_shipping_price(country, price):
    assert shipping_price(country) == price


def test_delivery_skips_the_weekend():
    assert delivery_date(date(2026, 1, 2)) == date(2026, 1, 7)


def test_page():
    result = page(list(range(45)), 3)
    assert result["products"] == [40, 41, 42, 43, 44]
    assert result["pages"] == 3
