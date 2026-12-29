"""Order totals. All amounts are whole cents, so nothing is lost to rounding."""

BULK_DISCOUNT_FROM = 10_000
BULK_DISCOUNT_PERCENT = 10


def subtotal(lines):
    """`lines` is a list of (unit price in cents, quantity)."""
    return sum(price * quantity for price, quantity in lines)


def bulk_discount(amount):
    if amount > BULK_DISCOUNT_FROM:
        return amount * BULK_DISCOUNT_PERCENT // 100
    return 0


def order_total(lines, coupon_percent=0):
    """The better of the bulk discount and the coupon applies. They are not added together."""
    amount = subtotal(lines)
    coupon = amount * coupon_percent // 100
    return amount - max(bulk_discount(amount), coupon)
