def split_bill(orders: list[int | float], tip_percent: int | float) -> list[int]:
    """Split a bill plus tip in proportion to each order. All amounts in cents.

    Floats appear in the signature only so the checker can show they are rejected.
    """
    if any(not isinstance(order, int) for order in orders):
        raise TypeError("orders must be ints, in cents")
    if not isinstance(tip_percent, int):
        raise TypeError("tip_percent must be an int")
    if len(orders) == 0:
        raise ValueError("orders must not be empty")
    if any(order < 0 for order in orders):
        raise ValueError("orders must not be negative")
    if tip_percent < 0:
        raise ValueError("tip_percent must not be negative")

    food = sum(orders)
    if food == 0:
        return [0] * len(orders)

    total = food + (food * tip_percent + 50) // 100
    shares = [order * total // food for order in orders]

    # Give leftover cents to the largest remainders; stable sort favors earlier people.
    leftover = total - sum(shares)
    by_remainder = sorted(range(len(orders)), key=lambda i: -(orders[i] * total % food))
    for i in by_remainder[:leftover]:
        shares[i] += 1
    return shares
