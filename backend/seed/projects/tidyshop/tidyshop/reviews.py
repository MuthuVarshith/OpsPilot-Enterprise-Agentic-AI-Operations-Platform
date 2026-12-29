"""Star ratings on product pages."""


def average_rating(ratings):
    """The average with one decimal."""
    total = sum(ratings)
    return round(total / len(ratings), 1)


def product_card(name, ratings):
    return {"name": name, "stars": average_rating(ratings), "reviews": len(ratings)}
