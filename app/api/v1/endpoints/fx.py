"""Exchange rates for showing amounts in US dollars. Read only: it converts nothing and stores nothing."""
from typing import Any, Dict

from fastapi import APIRouter, Depends

from app.config import settings
from app.core.security import require_viewer
from app.services import fx

router = APIRouter()


def _rate(value: Any):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return round(1 / v, 6) if v > 0 else None


@router.get("", summary="Approximate US-dollar value of one unit of each known currency (for showing 'about $X' beside the original amount)")
def rates(_user: dict = Depends(require_viewer)) -> Dict[str, Any]:
    st = fx.status()
    to_usd: Dict[str, Any] = {"USD": 1}
    for code, per_usd in (settings.FX_RATES or {}).items():           # ONE source for every dollar figure on old CAD and CNY rows: the stored rates in FX_RATES (the same ones the Sage export uses). A bad or zero rate is null, never a guess
        code = str(code).upper()
        if code != "USD":
            to_usd[code] = _rate(per_usd)
    live = {"CAD": st["cad_to_usd"], "CNY": st["cny_to_usd"]}           # today's market rate, for information only: it is never used in a total, so the Orders footer and the Sage tab cannot disagree
    return {"source": "stored rates (FX_RATES), the same as the Sage export", "as_of": None, "approximate": True, "to_usd": to_usd, "live_for_information_only": live, "live_source": st["source"], "live_as_of": st["as_of"],
            "note": "These rates are approximate. Show a converted figure only as 'about', beside the original amount; never use it in a stored total or a document. A currency not listed here has no rate."}
