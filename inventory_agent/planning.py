"""Deterministic purchasing arithmetic shared by the service and planner."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_HALF_UP, localcontext

ZERO = Decimal(0)
CENT = Decimal("0.01")


def decimal(value):
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("Expected a decimal number") from None
    if not number.is_finite():
        raise ValueError("Expected a finite number")
    return number


def money(value):
    return str(decimal(value).quantize(CENT, rounding=ROUND_HALF_UP))


def raw_eoq(annual_demand, ordering_cost, holding_cost):
    demand, ordering, holding = map(decimal, (annual_demand, ordering_cost, holding_cost))
    if min(demand, ordering, holding) < 0:
        raise ValueError("EOQ inputs must be nonnegative")
    if demand == 0 or ordering == 0:
        return ZERO
    if holding == 0:
        raise ValueError("Holding cost must be positive")
    return (2 * demand * ordering / holding).sqrt()


def ceil_pack(units, pack):
    return int((decimal(units) / pack).to_integral_value(rounding=ROUND_CEILING)) * pack


def unit_price(offer, units):
    tier = max(
        (tier for tier in offer["price_breaks"] if tier["minimum_units"] <= units),
        key=lambda tier: tier["minimum_units"], default=None,
    )
    return decimal((tier or offer)["unit_price"])


def cost_basket(offers, quantities):
    merchandise = sum((unit_price(offers[sku], units) * units for sku, units in quantities.items()), ZERO)
    terms = offers[next(iter(quantities))]
    ordering = decimal(terms["ordering_fee"])
    shipping = decimal(terms["shipping_fee"]) if merchandise < decimal(terms["free_shipping_at"]) else ZERO
    return {
        "merchandise": merchandise, "ordering_fee": ordering, "shipping_fee": shipping,
        "total": merchandise + ordering + shipping,
        "meets_minimum": merchandise >= decimal(terms["minimum_merchandise"]),
        "lines": [
            {"sku": sku, "units": units, "unit_price": money(unit_price(offers[sku], units))}
            for sku, units in sorted(quantities.items())
        ],
    }


def display_cost(cost):
    return {key: money(value) if isinstance(value, Decimal) else value for key, value in cost.items()}


def eoq_candidates(offer, annual_demand, holding_rate, cap):
    """Score rounded stationary points and feasible boundaries of each price/fee band."""
    demand, rate = decimal(annual_demand), decimal(holding_rate)
    if demand < 0 or rate <= 0:
        raise ValueError("Expected nonnegative demand and a positive holding rate")
    if demand == 0:
        return []
    pack = offer["pack"]
    tiers = sorted([(1, decimal(offer["unit_price"]))] + [
        (tier["minimum_units"], decimal(tier["unit_price"])) for tier in offer["price_breaks"]
    ])
    results = []
    for index, (threshold, price) in enumerate(tiers):
        upper = min(cap, tiers[index + 1][0] - 1) if index + 1 < len(tiers) else cap
        lower = ceil_pack(max(threshold, offer["moq"]), pack)
        minimum = decimal(offer["minimum_merchandise"])
        shipping_threshold = decimal(offer["free_shipping_at"])
        if price == 0:
            if minimum > 0:
                continue
            free_at = lower if shipping_threshold == 0 else upper + pack
        else:
            lower = max(lower, ceil_pack(minimum / price, pack))
            free_at = ceil_pack(shipping_threshold / price, pack)
        for start, end, shipping in (
            (lower, min(upper, free_at - pack), decimal(offer["shipping_fee"])),
            (max(lower, free_at), upper, ZERO),
        ):
            end = end // pack * pack
            if start > end:
                continue
            ordering = decimal(offer["ordering_fee"]) + shipping
            holding = price * rate
            ideal = raw_eoq(demand, ordering, holding) if holding else ZERO
            rounded = ceil_pack(ideal, pack)
            candidates = {start, end, min(end, max(start, rounded)), min(end, max(start, rounded - pack))}
            for units in sorted(candidates):
                annual_cost = demand * price + demand / units * ordering + units * holding / 2
                results.append((annual_cost, units, ideal))
    return sorted(results)


def dated_receipts(start, receipts):
    inbound = {}
    for receipt in receipts:
        due = max(start, date.fromisoformat(receipt["due_on"]))
        inbound[due] = inbound.get(due, 0) + receipt["units"]
    return inbound


def project_stock(on_hand, daily_demand, start, receipts, days=366):
    """Receive at the start of each day, then attempt to satisfy that day's demand."""
    demand = decimal(daily_demand)
    inbound = dated_receipts(start, receipts)
    balance = decimal(on_hand)
    gaps = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        balance += inbound.get(day, 0)
        if balance < demand:
            gaps.append(day)
        balance = max(ZERO, balance - demand)
    return gaps


def replenishment_need(on_hand, daily, start, due, days, receipts, safety_stock):
    """Units delivered on due that cover every later demand prefix and closing safety stock."""
    inbound = dated_receipts(start, receipts)
    balance = decimal(on_hand)
    needed = ZERO
    for offset in range(days):
        day = start + timedelta(days=offset)
        balance += inbound.get(day, 0) - daily
        if day < due:
            balance = max(ZERO, balance)
        else:
            needed = max(needed, -balance)
    return max(needed, safety_stock - balance)


def average_demand(rows, as_of, exclude_sales_ids):
    start = as_of - timedelta(days=90)
    in_window = {row["sales_id"]: row for row in rows if start <= date.fromisoformat(row["sold_on"]) < as_of}
    excluded = set(exclude_sales_ids)
    if not excluded <= {key for key, row in in_window.items() if row.get("annotation")}:
        raise ValueError("Only annotated sales IDs inside this SKU's prior 90 days may be excluded")
    total = sum(row["units"] for key, row in in_window.items() if key not in excluded)
    with localcontext() as ctx:
        ctx.prec = 28
        return Decimal(total) / 90, total
