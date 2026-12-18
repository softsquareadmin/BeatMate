import re

from backend.app.core.errors import AppError

OUTLET_TYPES = ("retailer", "wholesaler")
SCHEME_OUTLETS = {
    "prorated whole slabs": ("wholesaler",),
    "cascade slab": ("retailer",),
    "slab": OUTLET_TYPES,
}


def outlet_type(value=None):
    value = str(value or "retailer").strip().casefold()
    if value not in OUTLET_TYPES:
        raise AppError("Outlet type must be Retailer or Wholesaler")
    return value


def scheme_outlets(scheme):
    kind = " ".join(re.findall(r"[a-z0-9]+", scheme.scheme_type.casefold()))
    if kind in SCHEME_OUTLETS:
        return SCHEME_OUTLETS[kind]
    restriction = scheme.outlet_type.strip().casefold()
    if restriction in {"retailer", "retailers"}:
        return ("retailer",)
    if restriction in {"wholesaler", "wholesalers"}:
        return ("wholesaler",)
    return OUTLET_TYPES
