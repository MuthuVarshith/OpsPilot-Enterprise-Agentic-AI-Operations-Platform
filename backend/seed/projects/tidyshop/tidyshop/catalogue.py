"""Splits a product list into pages."""


def page_count(items, per_page):
    return items // per_page + 1


def page(products, number, per_page=20):
    """Page numbers start at 1."""
    start = (number - 1) * per_page
    return {
        "products": products[start : start + per_page],
        "page": number,
        "pages": page_count(len(products), per_page),
    }
