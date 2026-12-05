OUTPUT_LIMIT = 100


def limit_sample(total: int) -> tuple[int, bool]:
    if total > OUTPUT_LIMIT:
        return OUTPUT_LIMIT, True
    if total < -OUTPUT_LIMIT:
        return -OUTPUT_LIMIT, True
    return total, False
