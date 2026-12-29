"""GET /api/valuations/ — P/E, P/B, market cap per symbol and scope, with reasons (note) and freshness flags.

Filters: scope=standalone|consolidated (default standalone), symbol (comma list), entity_type (comma list of
operating|other|fund; default operating,other, i.e. funds are left out unless asked for), pe_min, pe_max, pb_max,
below_sector=true (P/E under the sector P/E), min_avg_value_b (average daily traded value, billion rials),
fresh=true (drop stale price / stale statements), exclude_base=true (drop base/negotiated-market symbols),
audited=true (current period audited), quality=true (drop earnings that look non-operating, like a one-off jump, or rest on unverified columns),
ordering=pe|pb|market_cap|avg_value|pe_vs_sector (prefix - for descending).
Money is in million rials unless a name says otherwise (`avg_value_b` is billion rials); eps and price in rials.
"""
from decimal import Decimal, InvalidOperation

from rest_framework import serializers
from rest_framework.generics import ListAPIView
from rest_framework.response import Response

from .excel_html import clean_text
from .market_models import DailyPrice, SymbolMapping
from .valuation import SCOPES, valuation

ENTITY_TYPES = ("operating", "other", "fund")
ORDERING = {"pe": "pe", "pb": "pb", "market_cap": "market_cap", "avg_value": "avg_value_b", "pe_vs_sector": "pe_vs_sector"}
_BILLION_IN_MILLION = Decimal(1000)


def _bool(value):
    if value is None:
        return None
    v = value.strip().lower()
    if v in ("1", "true", "yes", "y"):
        return True
    if v in ("0", "false", "no", "n"):
        return False
    raise serializers.ValidationError({"detail": f"invalid boolean: {value!r}"})


def _num(params, name):
    if not params.get(name):
        return None
    try:
        return Decimal(params[name])
    except InvalidOperation:
        raise serializers.ValidationError({"detail": f"{name} must be a number"})


def _f(x):
    return None if x is None else float(x)


def row(v):
    return {
        "symbol": v["symbol"], "scope": v["scope"], "entity_type": v["entity_type"], "board": v["board"],
        "period_end": v["period_end"], "period_months": v["period_months"], "audited": v["audited"],
        "price_date": v["price_date"].isoformat() if v["price_date"] else None, "close": _f(v["close"]),
        "eps": _f(v["eps"]), "tsetmc_eps": _f(v["tsetmc_eps"]), "eps_vs_tsetmc": _f(v["eps_vs_tsetmc"]),
        "pe": _f(v["pe"]), "sector_pe": _f(v["sector_pe"]), "pe_vs_sector": _f(v["pe_vs_sector"]), "pb": _f(v["pb"]),
        "market_cap": _f(v["market_cap"]), "ttm_net_income": _f(v["ttm_net_income"]),
        "avg_value_b": _f(v["avg_value_20d"] / _BILLION_IN_MILLION) if v["avg_value_20d"] is not None else None,
        "price_age_days": v["price_age_days"], "period_age_months": v["period_age_months"],
        "stale_price": v["stale_price"], "stale_statements": v["stale_statements"], "base_market": v["base_market"],
        "ttm_revenue": _f(v["ttm_revenue"]), "ttm_operating_profit": _f(v["ttm_operating_profit"]),
        "net_margin": _f(v["net_margin"]), "core_share": _f(v["core_share"]),
        "revenue_growth": _f(v["revenue_growth"]), "net_income_growth": _f(v["net_income_growth"]),
        "non_operating_profit": v["non_operating_profit"], "profit_jump": v["profit_jump"], "unverified": v["unverified"],
        "shares": v["shares"], "shares_at_period_end": v["shares_at_period_end"],
        "capital_changed": v["capital_changed"], "eps_period_shares": _f(v["eps_period_shares"]),
        "pb_if_cash_increase": _f(v["pb_if_cash_increase"]),
        "note": v["note"],
    }


class ValuationList(ListAPIView):
    pagination_class = None   # the list is short (one row per mapped symbol and scope); the client filters server-side

    def list(self, request, *args, **kwargs):
        p = request.query_params
        scope = p.get("scope") or "standalone"
        if scope not in SCOPES:
            raise serializers.ValidationError({"detail": "scope must be consolidated or standalone"})
        pe_min, pe_max, pb_max, min_value = _num(p, "pe_min"), _num(p, "pe_max"), _num(p, "pb_max"), _num(p, "min_avg_value_b")
        below, fresh, base, audited = _bool(p.get("below_sector")), _bool(p.get("fresh")), _bool(p.get("exclude_base")), _bool(p.get("audited"))
        quality = _bool(p.get("quality"))
        if p.get("entity_type"):
            entity_types = [x.strip() for x in p["entity_type"].split(",") if x.strip()]
            if any(x not in ENTITY_TYPES for x in entity_types):
                raise serializers.ValidationError({"detail": f"entity_type must be a list of {list(ENTITY_TYPES)}"})
        else:   # no symbol list and no entity_type: stocks and holdings only (a fund's P/E is not a valuation)
            entity_types = list(ENTITY_TYPES) if p.get("symbol") else ["operating", "other"]
        order = (p.get("ordering") or "pe").strip()
        key = ORDERING.get(order.lstrip("-"))
        if key is None:
            raise serializers.ValidationError({"detail": f"cannot order by {order!r}; allowed: {sorted(ORDERING)}"})
        symbols = ([clean_text(x) for x in p["symbol"].split(",") if x.strip()] if p.get("symbol") else
                   list(SymbolMapping.objects.filter(status__in=["matched", "manual"]).order_by("symbol").values_list("symbol", flat=True)))
        market_date = DailyPrice.objects.order_by("-date").values_list("date", flat=True).first()
        rows = []
        for sym in symbols:
            v = valuation(sym, SCOPES[scope], market_date=market_date)
            if v is None:
                continue
            r = row(v)
            if r["entity_type"] not in entity_types:
                continue
            if pe_min is not None and (r["pe"] is None or r["pe"] < float(pe_min)):
                continue
            if pe_max is not None and (r["pe"] is None or r["pe"] > float(pe_max)):
                continue
            if pb_max is not None and (r["pb"] is None or r["pb"] > float(pb_max)):
                continue
            if below and (r["pe_vs_sector"] is None or r["pe_vs_sector"] >= 1):
                continue
            if min_value is not None and (r["avg_value_b"] is None or r["avg_value_b"] < float(min_value)):
                continue
            if fresh and (r["stale_price"] or r["stale_statements"]):
                continue
            if base and r["base_market"]:
                continue
            if audited and r["audited"] is not True:
                continue
            if quality and (r["non_operating_profit"] or r["profit_jump"] or r["unverified"]):
                continue
            rows.append(r)
        present = [r for r in rows if r[key] is not None]
        missing = [r for r in rows if r[key] is None]
        present.sort(key=lambda r: r[key], reverse=order.startswith("-"))
        return Response({"count": len(rows), "results": present + missing})
