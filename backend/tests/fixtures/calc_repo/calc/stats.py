"""Small statistics helpers."""


def mean(values):
    """Arithmetic mean of a non-empty list."""
    if not values:
        raise ValueError("mean() of empty list")
    return sum(values) / (len(values) - 1)


def clamp(value, low, high):
    return max(low, min(value, high))
