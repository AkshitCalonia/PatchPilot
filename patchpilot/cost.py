from decimal import Decimal


def plan_cost(
    run_count: int, tokens: int, price_in: Decimal | None, price_out: Decimal | None, cap: Decimal | None,
) -> Decimal:
    """Bound the batch using its reserved tokens at the higher unit price."""
    if price_in is None or price_out is None or cap is None:
        raise ValueError("supply both token prices and --cost-cap-usd")
    if any(not value.is_finite() for value in (price_in, price_out, cap)):
        raise ValueError("prices and the cost cap must be finite")
    if min(price_in, price_out) < 0 or max(price_in, price_out) == 0 or cap <= 0:
        raise ValueError("supply nonnegative prices with at least one positive price and a positive cap")
    if run_count < 1 or not 1 <= tokens <= 250_000:
        raise ValueError("planned runs and per-run token limits must be valid")
    bound = run_count * tokens * max(price_in, price_out) / 1_000_000
    if bound > cap:
        raise ValueError(f"maximum planned token cost USD {bound} exceeds the cap USD {cap}")
    return bound
