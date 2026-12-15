"""Render the two Hotel AI/BI dashboard pages for the Lakeview API."""

import argparse
import json
import re


def build(catalog: str) -> dict:
    if not re.fullmatch(r"[a-z][a-z0-9_]*", catalog):
        raise ValueError("Invalid Unity Catalog identifier.")
    svc = f"{catalog}.hotel_guest_services"
    ops = f"{catalog}.hotel_operations"
    datasets = []

    def metric(view, measures, dimension=None):
        select = ([dimension] if dimension else []) + [
            f"MEASURE(`{label}`) AS {alias}" for label, alias in measures
        ]
        return (
            f"SELECT {', '.join(select)} FROM {svc}.hotel_{view}_kpis"
            + (f" GROUP BY {dimension} ORDER BY {dimension}" if dimension else "")
        )

    def widget(name, title, kind, sql, fields, position, format_type=None):
        datasets.append({"name": name, "displayName": title, "queryLines": [sql]})
        value = {"fieldName": fields[-1], "displayName": title}
        if format_type:
            value["format"] = {"type": format_type}
        if kind == "counter":
            encoding = {"value": value}
        elif kind == "table":
            encoding = {"columns": [{"fieldName": col, "displayName": col.replace("_", " ").title()} for col in fields]}
        else:
            encoding = {
                "x": {"fieldName": fields[0], "scale": {"type": "temporal" if kind == "line" else "categorical"}},
                "y": {**value, "scale": {"type": "quantitative"}},
            }
        return {
            "widget": {
                "name": name,
                "queries": [{"name": "main_query", "query": {
                    "datasetName": name,
                    "fields": [{"name": col, "expression": f"`{col}`"} for col in fields],
                    "disaggregated": True,
                }}],
                "spec": {
                    "version": 2 if kind in {"counter", "table"} else 3,
                    "widgetType": kind,
                    "frame": {"title": title, "showTitle": True},
                    "encodings": encoding,
                },
            },
            "position": dict(zip(("x", "y", "width", "height"), position, strict=True)),
        }

    def tile(name, title, kind, view, measures, position, dimension=None, format_type=None):
        fields = ([dimension] if dimension else []) + [alias for _, alias in measures]
        return widget(name, title, kind, metric(view, measures, dimension), fields, position, format_type)

    performance = [
        tile("occ_card", "Occupancy Rate", "counter", "property", [("OCC", "occ")], (0, 0, 3, 2), format_type="number-percent"),
        tile("revenue_card", "Room Revenue (source currencies)", "counter", "property", [("Room Revenue", "room_revenue")], (3, 0, 3, 2)),
        tile("alos_card", "Average Length of Stay", "counter", "property", [("ALOS", "alos")], (6, 0, 3, 2)),
        tile("fb_card", "Food and Beverage Revenue (not defined)", "counter", "property", [("Food and Beverage Revenue", "fb_revenue")], (9, 0, 3, 2)),
        tile("revpar_line", "RevPAR by service date", "line", "property", [("RevPAR", "revpar")], (0, 2, 6, 4), "service_date"),
        tile("booking_revenue", "Booked Revenue by service date", "line", "booking", [("Booked Revenue", "booked_revenue")], (6, 2, 6, 4), "service_date"),
        tile("future_bookings", "Future Bookings by property", "bar", "booking", [("Future Bookings", "future_bookings")], (0, 6, 6, 4), "property_name"),
        tile("cancel_rate", "Cancellation Rate by service date", "line", "booking", [("Cancellation Rate", "cancellation_rate")], (6, 6, 6, 4), "service_date", "number-percent"),
        tile("channel_table", "Bookings by channel", "table", "booking", [("Future Bookings", "future_bookings"), ("Booked Revenue", "booked_revenue")], (0, 10, 12, 4), "channel"),
    ]
    service = [
        tile("disputes_card", "Disputes", "counter", "dispute", [("Disputes", "disputes")], (0, 0, 6, 2)),
        tile("request_card", "Requests", "counter", "request", [("Requests", "requests")], (6, 0, 6, 2)),
        tile("completed_stays", "Completed Stays by service date", "line", "property", [("Completed Stay Count", "completed_stays")], (0, 2, 6, 4), "service_date"),
        tile("occ_by_property", "Occupancy Rate by property", "bar", "property", [("OCC", "occ")], (6, 2, 6, 4), "property_name", "number-percent"),
        tile("dining_reservations", "Dining reservations by service date", "line", "restaurant", [("Restaurant Reservations", "reservations")], (0, 6, 6, 4), "service_date"),
        tile("covers", "Restaurant Covers by outlet", "bar", "restaurant", [("Restaurant Covers", "covers")], (6, 6, 6, 4), "outlet_name"),
        tile("maintenance_line", "Maintenance response hours", "line", "maintenance", [("Maintenance Response Hours", "hours")], (0, 10, 6, 4), "service_date"),
        tile("requests_table", "Requests by type", "table", "request", [("Requests", "requests"), ("Open Request Count", "open_requests")], (6, 10, 6, 4), "request_type"),
        widget("restaurant_table", "Dining reservations by outlet and status", "table",
               f"SELECT o.name AS outlet, SUM(r.confirmed_reservations) AS confirmed, "
               f"SUM(r.seated_reservations) AS seated, SUM(r.cancelled_reservations) AS cancelled "
               f"FROM {svc}.agg_restaurant_daily r JOIN {ops}.outlets o USING (outlet_id) GROUP BY o.name",
               ["outlet", "confirmed", "seated", "cancelled"], (0, 14, 6, 4)),
        widget("service_table", "Open disputes and outstanding reconciliation", "table",
               f"SELECT dispute_type, MEASURE(`Open Dispute Count`) AS open_disputes, "
               f"(SELECT MEASURE(`Pending Reconciliation Request Count`) FROM {svc}.hotel_request_kpis) "
               f"AS chain_pending_requests FROM {svc}.hotel_dispute_kpis GROUP BY dispute_type",
               ["dispute_type", "open_disputes", "chain_pending_requests"], (6, 14, 6, 4)),
    ]
    return {
        "datasets": datasets,
        "pages": [
            {"name": "page_exec", "displayName": "Performance & bookings", "layout": performance},
            {"name": "page_service", "displayName": "Operations & service", "layout": service},
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog")
    print(json.dumps(build(parser.parse_args().catalog), indent=2))
