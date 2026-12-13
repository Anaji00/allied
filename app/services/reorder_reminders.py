"""Per-plant reorder reminders: which wear parts at which plant are due for replacement soon, from the equipment register and Allied's own reorder history, and a customer reminder DRAFT for one plant.
The list is read only. A draft is made only on a person's request, waits for a person to send it, and carries no price and no vendor. Nothing is sent from here."""
import re
from typing import Any, Dict, Optional

from app.core.audit import audit_log

HORIZON_DAYS = 45
_EMAIL = re.compile(r"[^@\s,;<>()\[\]\"']+@[^@\s,;<>()\[\]\"']+\.[^@\s,;<>()\[\]\"']{2,}")


def _engine():
    from app.services.sales_service import SalesService

    return SalesService()


def due(horizon_days: int = HORIZON_DAYS, customer_id: str = "", engine: Optional[Any] = None) -> Dict[str, Any]:
    """Parts due within `horizon_days` (or already past), grouped by customer and plant, soonest first."""
    eng = engine or _engine()
    horizon = max(1, min(int(horizon_days), 365))
    plants: Dict[tuple, Dict[str, Any]] = {}
    for e in eng.get_predictive_equipment(customer_id or None):
        if e.days_remaining > horizon:
            continue
        key = (e.customer_id, e.plant_location)
        p = plants.setdefault(key, {"customer_id": e.customer_id, "customer": e.customer_name, "plant": e.plant_location, "parts": []})
        p["parts"].append({"equipment_tag": e.equipment_tag, "component": e.component_name, "item": e.suggested_replacement_sku, "days_remaining": e.days_remaining,
                           "projected_date": e.projected_replacement_date, "wear_pct": e.estimated_wear_pct, "alert": e.alert_level, "basis": e.lifespan_basis, "basis_detail": e.lifespan_basis_detail,
                           "last_service_order": e.last_service_order})
    out = sorted(plants.values(), key=lambda p: min(x["days_remaining"] for x in p["parts"]))
    for p in out:
        p["parts"].sort(key=lambda x: x["days_remaining"])
        p["soonest_days"] = p["parts"][0]["days_remaining"]
        p["item_key"] = f"reorder:{p['customer_id']}:{p['plant']}"
        p["open_link"] = f"/accounts/customer:{p['customer_id']}"
    return {"horizon_days": horizon, "plants": out, "total_parts": sum(len(p["parts"]) for p in out),
            "note": "Dates are estimates from how long each part lasted before. A reminder is a draft for a person to send; nothing goes out by itself."}


def draft(customer_id: str, plant: str, to: str, user: Dict[str, Any], horizon_days: int = HORIZON_DAYS, engine: Optional[Any] = None) -> Dict[str, Any]:
    from app.services.assistant import agent
    from app.services.assistant.tools import TOOLS

    to = str(to or "").strip()
    if not _EMAIL.fullmatch(to):
        raise ValueError("Give the email address of the person at the plant who should get this reminder.")
    if not str(customer_id or "").strip():
        raise ValueError("Say which customer the plant belongs to (customer_id): plant names repeat across customers.")
    found = [p for p in due(horizon_days, customer_id, engine)["plants"] if p["plant"] == plant and p["customer_id"] == customer_id]
    if not found:
        raise LookupError("Nothing is due at that plant in this time.")
    p = found[0]
    lines = ["Hello,", "", f"Going by when these parts were last replaced at {p['plant']}, the following may be coming up for replacement:", ""]
    for x in p["parts"]:
        when = "now" if x["days_remaining"] <= 0 else f"around {x['projected_date']}" if x.get("projected_date") else f"in about {x['days_remaining']} days"
        lines.append(f"  - {x['component']} ({x['item']}): {when}")
    lines += ["", "If you would like a quote or want us to start these early, just reply to this email.", "", "Thank you,", "Allied Welding Systems"]
    args = {"to": to, "subject": f"Parts that may be due for replacement at {p['plant']}", "body": "\n".join(lines), "_audience": "customer"}
    action = agent._propose(TOOLS["send_email"], args, user)
    audit_log(action="REORDER_REMINDER_DRAFTED", resource_type="CUSTOMER", resource_id=str(customer_id), actor_email=user.get("email", ""), actor_role=user.get("role", ""), detail=f"{p['plant']}: {len(p['parts'])} parts")
    return {"drafted": True, "action_id": action["id"], "version": action.get("version"), "to": to, "subject": args["subject"], "parts": len(p["parts"]), "message": "Draft saved for approval. Nothing was sent."}
