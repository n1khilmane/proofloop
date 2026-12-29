def refund(paid: int, already_refunded: int, requested: int) -> int:
    """Amount to refund now, in cents. This version has a bug on purpose."""
    if requested < 0:
        raise ValueError("requested must not be negative")
    return min(requested, paid)
