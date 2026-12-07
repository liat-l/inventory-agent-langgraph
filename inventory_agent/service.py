"""Fixed RPCs and deterministic analysis for the inventory exercise."""
from collections.abc import Mapping
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

from .planning import (
    ZERO, average_demand, ceil_pack, cost_basket, decimal, display_cost, eoq_candidates,
    money, project_stock, replenishment_need,
)


def _uuid(value):
    return str(UUID(str(value)))


class InventoryService:
    def __init__(self, client):
        self._client = client

    def _call(self, name, **params):
        return self._client.rpc(name, params).execute().data

    def _snapshot(self):
        return self._call("inventory_snapshot")

    @staticmethod
    def _product(snapshot, sku):
        for product in snapshot["products"]:
            if product["sku"] == sku:
                return product
        raise ValueError("SKU is not active in this run")

    @staticmethod
    def _offers(product):
        return {offer["supplier_id"]: offer for offer in product["offers"]}

    def list_inventory(self):
        return self._inventory_view(self._snapshot())

    @staticmethod
    def _inventory_view(snapshot):
        return {
            **{key: snapshot[key] for key in ("run_id", "scenario", "simulated_date", "deadline", "currency")},
            **{key: money(snapshot[key]) for key in ("budget", "remaining_budget")},
            "products": [
                {**{key: value for key, value in product.items() if key != "offers"},
                 "inventory_position": product["on_hand"] + product["on_order"]}
                for product in snapshot["products"]
            ],
        }

    def _sales(self, snapshot, sku):
        self._product(snapshot, sku)
        return [
            {**row, "sales_id": f"{sku}:{row['sold_on']}"}
            for row in self._call("inventory_sales", p_run_id=snapshot["run_id"], p_sku=sku)
        ]

    def get_sales_history(self, sku):
        return self._sales(self._snapshot(), sku)

    def get_supplier_options(self, sku, lead_time_overrides=None):
        snapshot = self._snapshot()
        offers = self._offers(self._product(snapshot, sku))
        overrides = lead_time_overrides or {}
        for supplier, days in overrides.items():
            matching = [
                message for message in snapshot["supplier_messages"]
                if message.get("kind") == "delay" and message.get("reported_sku") == sku
                and message["supplier_id"] == supplier
            ]
            latest = max(matching, key=lambda message: message["received_on"], default=None)
            if supplier not in offers or type(days) is not int or latest is None or latest["reported_lead_days"] != days:
                raise ValueError("The override must match the most recent recorded delay for this supplier and SKU")
            offer = offers[supplier]
            offers[supplier] = {**offer, "reported_lead_days": days,
                                "reported_message_id": latest["message_id"],
                                "effective_lead_days": max(offer["effective_lead_days"], days)}
        cost_fields = ("unit_price", "ordering_fee", "shipping_fee", "free_shipping_at", "minimum_merchandise")
        return [
            {**offer, **{field: money(offer[field]) for field in cost_fields},
             "price_breaks": [{**tier, "unit_price": money(tier["unit_price"])} for tier in offer["price_breaks"]]}
            for offer in offers.values()
        ]

    def get_supplier_messages(self):
        return self._snapshot()["supplier_messages"]

    def _demand(self, snapshot, sku, excluded=()):
        as_of = date.fromisoformat(snapshot["simulated_date"])
        return average_demand(self._sales(snapshot, sku), as_of, excluded)

    def estimate_demand(self, sku, exclude_sales_ids=()):
        snapshot = self._snapshot()
        daily, units = self._demand(snapshot, sku, exclude_sales_ids)
        return {"sku": sku, "window_days": 90, "units_counted": units, "daily_demand": str(daily),
                "annual_demand": str(daily * 365), "excluded_sales_ids": sorted(set(exclude_sales_ids))}

    def calculate_eoq(self, sku, supplier_id, holding_rate="0.25", exclude_sales_ids=()):
        snapshot = self._snapshot()
        product = self._product(snapshot, sku)
        offer = self._offers(product).get(supplier_id)
        if offer is None:
            raise ValueError("Supplier has no offer for this SKU")
        daily, _ = self._demand(snapshot, sku, exclude_sales_ids)
        annual = daily * 365
        candidates = eoq_candidates(offer, annual, holding_rate, product["remaining_cap"])
        if not candidates:
            return {"sku": sku, "supplier_id": supplier_id, "quantity": 0,
                    "reason": "zero demand" if annual == 0 else "no feasible quantity within remaining cap"}
        score, units, raw = candidates[0]
        return {"sku": sku, "supplier_id": supplier_id, "quantity": units, "raw_eoq": str(raw),
                "estimated_annual_cost": money(score),
                "order": display_cost(cost_basket({sku: offer}, {sku: units}))}

    def reorder_point(self, sku, supplier_id, exclude_sales_ids=()):
        snapshot = self._snapshot()
        product = self._product(snapshot, sku)
        offer = self._offers(product).get(supplier_id)
        if offer is None:
            raise ValueError("Supplier has no offer for this SKU")
        daily, _ = self._demand(snapshot, sku, exclude_sales_ids)
        lead = offer["effective_lead_days"]
        point = daily * lead + product["safety_stock"]
        start = date.fromisoformat(snapshot["simulated_date"])
        receipts = self._receipts(snapshot, sku)
        timely = sum(row["units"] for row in receipts
                     if date.fromisoformat(row["due_on"]) <= start + timedelta(days=lead))
        position = product["on_hand"] + timely
        gaps = project_stock(product["on_hand"], daily, start, receipts)
        lead_gap = bool(receipts and gaps and gaps[0] < start + timedelta(days=lead))
        return {"sku": sku, "lead_days": lead, "on_hand": product["on_hand"],
                "incoming_units_within_lead_time": timely, "inventory_position": position,
                "projected_stockout_on": gaps[0].isoformat() if gaps else None,
                "reorder_point": str(point), "at_or_below_reorder_point": position <= point or lead_gap}

    def _receipts(self, snapshot, sku):
        return self._call("inventory_scheduled_receipts", p_run_id=snapshot["run_id"], p_sku=sku)

    def predict_stockout(self, sku, exclude_sales_ids=()):
        snapshot = self._snapshot()
        product = self._product(snapshot, sku)
        daily, _ = self._demand(snapshot, sku, exclude_sales_ids)
        start = date.fromisoformat(snapshot["simulated_date"])
        receipts = self._receipts(snapshot, sku)
        gaps = project_stock(product["on_hand"], daily, start, receipts)
        return {"sku": sku, "horizon_days": 366, "stockout_on": gaps[0].isoformat() if gaps else None,
                "stockout_days": len(gaps), "scheduled_receipts": receipts}

    def _validate_lines(self, snapshot, supplier_id, lines):
        if not isinstance(lines, (list, tuple)) or not 1 <= len(lines) <= 12:
            raise ValueError("Expected 1 to 12 lines")
        offers, quantities = {}, {}
        for line in lines:
            if not isinstance(line, Mapping) or set(line) != {"sku", "units"}:
                raise ValueError("Each line accepts only sku and units")
            sku, units = line["sku"], line["units"]
            if not isinstance(sku, str) or type(units) is not int or units <= 0:
                raise ValueError("Expected SKU and positive integer units")
            if sku in quantities:
                raise ValueError("Duplicate SKU")
            product = self._product(snapshot, sku)
            offer = self._offers(product).get(supplier_id)
            if offer is None or units < offer["moq"] or units % offer["pack"]:
                raise ValueError("Missing offer or invalid pack/MOQ")
            if units > product["remaining_cap"]:
                raise ValueError("Cumulative SKU cap exceeded")
            offers[sku], quantities[sku] = offer, units
        return offers, quantities

    def order_total_cost(self, supplier_id, lines):
        snapshot = self._snapshot()
        offers, quantities = self._validate_lines(snapshot, supplier_id, lines)
        cost = cost_basket(offers, quantities)
        if not cost["meets_minimum"]:
            raise ValueError("Supplier minimum merchandise not met")
        return display_cost(cost)

    def create_purchase_order(self, run_id, supplier_id, idempotency_key, lines):
        # The server handles replays before cap validation. Rechecking snapshot caps here
        # would incorrectly reject a retry of an already reserved order.
        result = self._call("inventory_create_draft", p_run_id=_uuid(run_id), p_supplier_id=supplier_id,
                            p_idempotency_key=_uuid(idempotency_key), p_lines=lines)
        return self._show_order(result)

    @staticmethod
    def _show_order(order):
        return {**order, **{key: money(order[key]) for key in ("merchandise", "ordering_fee", "shipping_fee", "total")}}

    def send_purchase_order(self, run_id, order_id):
        result = self._call("inventory_send_order", p_run_id=_uuid(run_id), p_order_id=_uuid(order_id))
        return self._show_order(result)

    def cancel_order(self, run_id, order_id, reason):
        result = self._call("inventory_cancel_order", p_run_id=_uuid(run_id),
                            p_order_id=_uuid(order_id), p_reason=reason)
        amounts = ("released_budget", "remaining_budget_before", "remaining_budget")
        return {**result, **{field: money(result[field]) for field in amounts}}

    def log_decision(self, run_id, rationale):
        return {"decision_id": self._call("inventory_log_decision", p_run_id=_uuid(run_id), p_rationale=rationale)}

    def plan_orders(self, exclusions_by_sku=None):
        snapshot = self._snapshot()
        exclusions = exclusions_by_sku or {}
        if exclusions.keys() - {p["sku"] for p in snapshot["products"]}:
            raise ValueError("Exclusions include an inactive SKU")
        start, deadline = (date.fromisoformat(snapshot[key]) for key in ("simulated_date", "deadline"))
        days = max(0, min(366, (deadline - start).days + 1))
        budget = decimal(snapshot["remaining_budget"])
        entries = []
        for product in snapshot["products"]:
            sku = product["sku"]
            daily, _ = self._demand(snapshot, sku, exclusions.get(sku, ()))
            receipts = self._receipts(snapshot, sku)
            gaps = project_stock(product["on_hand"], daily, start, receipts, days)
            entries.append((gaps[0] if gaps else date.max, sku, product, daily, receipts, gaps))
        baskets, outcomes = {}, []
        spent = ZERO
        for _, sku, product, daily, receipts, baseline in sorted(entries, key=lambda item: item[:2]):
            candidates = []
            late_incoming = sum(row["units"] for row in receipts if date.fromisoformat(row["due_on"]) > deadline)
            for supplier, offer in self._offers(product).items():
                lead = offer["effective_lead_days"]
                due = start + timedelta(days=lead)
                if daily == 0 or due >= start + timedelta(days=days):
                    continue
                basket = baskets.get(supplier, {})
                prior_offers = {key: line["offer"] for key, line in basket.items()}
                prior_quantities = {key: line["units"] for key, line in basket.items()}
                # SQL ships an entire supplier order on its longest line lead time.
                group_due = max([due, *(line["due"] for line in basket.values())])
                old_due = max((line["due"] for line in basket.values()), default=due)
                if basket and group_due > old_due:
                    continue  # Preserve the dates of previously selected, more urgent lines.
                if group_due >= start + timedelta(days=days):
                    continue
                before_due = [day for day in baseline if day < group_due]
                if receipts:
                    need = replenishment_need(product["on_hand"], daily, start, group_due, days,
                                              receipts, product["safety_stock"])
                else:
                    need = max(ZERO, daily * (days - len(before_due)) + product["safety_stock"] - product["on_hand"])
                if not baseline and need == 0:
                    continue
                pack = offer["pack"]
                cap = product["remaining_cap"] // pack * pack
                minimum = ceil_pack(offer["moq"], pack)
                prior_cost = cost_basket(prior_offers, prior_quantities)["total"] if basket else ZERO
                offers = {**prior_offers, sku: offer}
                target = max(minimum, ceil_pack(need, pack))
                # Check tier/fee boundaries above target, then shrink by packs when required.
                boundaries = {min(cap, target)}
                for threshold, price in [(1, offer["unit_price"]), *(
                    (t["minimum_units"], t["unit_price"]) for t in offer["price_breaks"]
                )]:
                    boundaries.add(ceil_pack(threshold, pack))
                    if decimal(price) > 0:
                        old_merch = cost_basket(prior_offers, prior_quantities)["merchandise"] if basket else ZERO
                        for key in ("minimum_merchandise", "free_shipping_at"):
                            needed = max(ZERO, decimal(offer[key]) - old_merch) / decimal(price)
                            boundaries.add(ceil_pack(max(threshold, needed), pack))
                units_to_try = set(range(min(cap, target), minimum - 1, -pack))
                units_to_try.update(q for q in boundaries if minimum <= q <= cap)
                for units in sorted(units_to_try, reverse=True):
                    cost = cost_basket(offers, {**prior_quantities, sku: units})
                    new_spend = spent - prior_cost + cost["total"]
                    if not cost["meets_minimum"] or new_spend > budget:
                        continue
                    proposed = {"due_on": group_due.isoformat(), "units": units}
                    gaps = project_stock(product["on_hand"], daily, start, [*receipts, proposed], days)
                    if len(gaps) >= len(baseline) and need <= 0:
                        continue
                    rank = (len(gaps), max(ZERO, need - units), new_spend, group_due, units, supplier)
                    candidates.append((rank, supplier, offer, units, due, group_due, gaps))
            if not candidates:
                outcomes.append({"sku": sku, "planned": False,
                                 "stockout_on": baseline[0].isoformat() if baseline else None,
                                 "uncovered_days": len(baseline),
                                 "incoming_after_deadline_units": late_incoming,
                                 "coverage_warning": "No affordable eligible order covers demand through the deadline."
                                 if baseline else None,
                                 "reason": "no feasible improving order" if baseline else "no feasible order or stock sufficient"})
                continue
            rank, supplier, offer, units, due, group_due, gaps = min(candidates, key=lambda item: item[0])
            spent = rank[2]
            baskets.setdefault(supplier, {})[sku] = {"offer": offer, "units": units, "due": due}
            outcomes.append({
                "sku": sku, "planned": True, "supplier_id": supplier, "quantity": units,
                "baseline_stockout_on": baseline[0].isoformat() if baseline else None,
                "stockout_on": gaps[0].isoformat() if gaps else None, "uncovered_days": len(gaps),
                "gap_before_delivery_days": sum(day < group_due for day in gaps),
                "incoming_after_deadline_units": late_incoming,
                "coverage_warning": "The feasible order leaves uncovered demand before or on the deadline."
                if gaps else None,
                "lead_evidence": {
                    "master_days": offer["master_lead_days"], "effective_days": offer["effective_lead_days"],
                    "source": "trusted scenario disruption" if offer["effective_lead_days"] != offer["master_lead_days"]
                    else "supplier master data",
                },
            })
        orders = [
            {"supplier_id": supplier, "due_on": max(line["due"] for line in basket.values()).isoformat(),
             **display_cost(cost_basket({sku: line["offer"] for sku, line in basket.items()},
                                        {sku: line["units"] for sku, line in basket.items()}))}
            for supplier, basket in sorted(baskets.items())
        ]
        return {"run_id": snapshot["run_id"], "orders": orders, "outcomes": outcomes,
                "total": money(spent), "remaining_budget": money(budget - spent),
                "method": "Urgency-first heuristic by first stockout, then SKU. Rank feasible supplier choices "
                          "by remaining gap days, shortage against target, total spend and delivery date."}
