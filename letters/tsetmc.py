"""TSETMC (tsetmc.com) HTTP client and PURE parsers / price-adjustment helpers.

Endpoints are unofficial (verified from a browser on 2026-12-17, may change):
  GET {BASE}/Instrument/GetInstrumentSearch/<text>            -> {"instrumentSearch": [...]}
  GET {BASE}/Instrument/GetInstrumentInfo/<insCode>           -> {"instrumentInfo": {...}}
  GET {BASE}/ClosingPrice/GetClosingPriceDailyList/<insCode>/<n> -> {"closingPriceDaily": [...]}  (newest first; n=0 -> full history)
"""
import json
import logging
import os
import re
import time
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import NamedTuple
from urllib.parse import quote

import requests
from django.conf import settings

from .excel_html import clean_text, squash

log = logging.getLogger(__name__)

BASE = "https://cdn.tsetmc.com/api"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
    "Origin": "https://tsetmc.com",
    "Referer": "https://tsetmc.com/",
}
FLOW_DERIVATIVES = 3   # «بازار مشتقه»: options/futures carry symbols like ضملی1000, never the stock itself


class TsetmcRateLimited(RuntimeError):
    pass


class TsetmcBlocked(RuntimeError):
    """403 etc.: usually a non-Iranian IP or a block. Stop and check in the browser."""


class TsetmcClient:
    def __init__(self, session=None, min_delay=None):
        self.session = session or requests.Session()
        self.session.headers.update(HEADERS)
        proxy = getattr(settings, "TSETMC_PROXY", "") or getattr(settings, "CODAL_PROXY", "")
        if proxy:
            self.session.proxies.update({"http": proxy, "https": proxy})
        if min_delay is None:
            min_delay = float(getattr(settings, "TSETMC_MIN_DELAY_SECONDS", os.getenv("TSETMC_MIN_DELAY_SECONDS", "1.5")))
        self.min_delay = min_delay
        self.base = getattr(settings, "TSETMC_BASE_URL", BASE).rstrip("/")
        self._last = 0.0

    def _wait(self):
        gap = time.monotonic() - self._last
        if gap < self.min_delay:
            time.sleep(self.min_delay - gap)
        self._last = time.monotonic()

    def get_json(self, path):
        self._wait()
        r = self.session.get(f"{self.base}/{path}", timeout=30)
        if r.status_code == 429:
            raise TsetmcRateLimited("429 from TSETMC; wait before retrying")
        if r.status_code in (401, 403):
            raise TsetmcBlocked(f"{r.status_code} from TSETMC (IP blocked or not allowed)")
        r.raise_for_status()
        return json.loads(r.text, parse_float=Decimal)   # exact decimals, no float noise

    def search(self, text):
        return self.get_json(f"Instrument/GetInstrumentSearch/{quote(text)}")

    def instrument_info(self, ins_code):
        return self.get_json(f"Instrument/GetInstrumentInfo/{ins_code}")

    def daily_prices(self, ins_code, days=0):
        return self.get_json(f"ClosingPrice/GetClosingPriceDailyList/{ins_code}/{days}")


# ---------------------------------------------------------------- pure parsers
def _dec(x):
    if x is None or x == "":
        return None
    try:
        return Decimal(str(x))
    except InvalidOperation:
        return None


def _int(x):
    d = _dec(x)
    return None if d is None else int(d)


def tidy_name(s) -> str:
    """Clean a TSETMC name: Persian letters, no ZWNJ dangling before a space / at the end."""
    return re.sub("\u200c(?=\\s|$)", "", clean_text(s))


def symbol_key(s) -> str:
    """Matching key for symbols: no spaces / ZWNJ, Persian ی/ک and ASCII digits."""
    return squash(s)


def parse_search(data) -> list[dict]:
    out = []
    for it in (data or {}).get("instrumentSearch", []) or []:
        out.append({
            "ins_code": str(it.get("insCode", "")),
            "symbol": clean_text(it.get("lVal18AFC")),
            "name": tidy_name(it.get("lVal30")),
            "flow": it.get("flow"),
        })
    return [c for c in out if c["ins_code"]]


def pick_candidates(symbol: str, found: list[dict]) -> list[dict]:
    """Exact symbol matches among non-derivative instruments (one insCode each)."""
    key, seen, out = symbol_key(symbol), set(), []
    for c in found:
        if c["flow"] == FLOW_DERIVATIVES or symbol_key(c["symbol"]) != key or c["ins_code"] in seen:
            continue
        seen.add(c["ins_code"])
        out.append(c)
    return out


# ------------------------------------------------- smarter, still cautious matching
# Codal fund symbols often carry a suffix TSETMC does not use («آشنا ثابت»,
# «برلیان بازار»); searching the stripped core finds the fund. The reverse risk
# is worse: a debt/bond/filter instrument that merely shares a word with the
# stock («دخانیات» -> a filter, «شهر فرش» -> murabaha bonds). Wrong mapping is
# worse than no mapping, so debt-like candidates are rejected outright and
# fuzzy matches auto-map only when they are unique and near-identical.
FUND_SUFFIXES = ("بازار", "ثابت", "سهام", "یکم", "دوم", "سوم")
REJECT_WORDS = ("مرابحه", "اوراق", "صکوک", "اجاره", "فیلتر", "اختیار", "آتی",
                "سلف", "خزانه", "گام", "مشارکت", "رهنی", "منفعت")


def strip_fund_suffix(symbol: str) -> str:
    """«آشنا ثابت» -> «آشنا»; unchanged when no known suffix is present."""
    words = clean_text(symbol).split()
    while len(words) > 1 and words[-1] in FUND_SUFFIXES:
        words.pop()
    return " ".join(words)


def search_variants(symbol: str) -> list[str]:
    """Search texts to try, cheapest first: the symbol itself, then its core."""
    key = clean_text(symbol)
    core = strip_fund_suffix(key)
    return [key] if core == key else [key, core]


def reject_reason(candidate: dict):
    """Why this candidate can never be the stock/fund itself, or None."""
    if candidate.get("flow") == FLOW_DERIVATIVES:
        return "derivative instrument"
    text = symbol_key(candidate.get("symbol", "")) + symbol_key(candidate.get("name", ""))
    for word in REJECT_WORDS:
        if symbol_key(word) in text:
            return f"debt/filter-like instrument ({word})"
    return None


def _similarity(a: str, b: str) -> float:
    from difflib import SequenceMatcher
    return SequenceMatcher(None, a, b).ratio()


def smart_candidates(symbol: str, found: list[dict]) -> dict:
    """Classify search hits for one Codal symbol.

    -> {"auto": candidate or None, "review": [candidate+reason+score, ...]}
    Auto-map only on: exact symbol, exact stripped-core symbol, or a unique
    fuzzy symbol match scoring >= 0.92 and clearly ahead of the runner-up.
    Everything else is returned for human review with its reason.
    """
    key, core_key = symbol_key(symbol), symbol_key(strip_fund_suffix(symbol))
    seen, usable, review = set(), [], []
    for c in found:
        if c["ins_code"] in seen:
            continue
        seen.add(c["ins_code"])
        reason = reject_reason(c)
        if reason:
            if c.get("flow") != FLOW_DERIVATIVES:   # derivatives are noise, not review material
                review.append({**c, "reason": reason, "score": 0.0})
        else:
            usable.append(c)
    exact = [c for c in usable if symbol_key(c["symbol"]) == key]
    core = [c for c in usable if symbol_key(c["symbol"]) == core_key and core_key != key]
    for group, why in ((exact, "exact symbol"), (core, "exact core symbol after fund-suffix strip")):
        if len(group) == 1:
            return {"auto": {**group[0], "reason": why, "score": 1.0}, "review": review}
        if len(group) > 1:
            review += [{**c, "reason": f"{why}, but {len(group)} instruments share it",
                        "score": 1.0} for c in group]
            return {"auto": None, "review": review}
    scored = sorted(
        ({**c, "score": round(_similarity(core_key, symbol_key(c["symbol"])), 3)}
         for c in usable),
        key=lambda c: c["score"], reverse=True)
    if scored and scored[0]["score"] >= 0.92 and (
            len(scored) == 1 or scored[0]["score"] - scored[1]["score"] >= 0.05):
        return {"auto": {**scored[0], "reason": "unique near-identical symbol"},
                "review": review + [{**c, "reason": "weaker fuzzy match"} for c in scored[1:5]]}
    review += [{**c, "reason": "fuzzy only; not confident enough to auto-map"}
               for c in scored[:5]]
    return {"auto": None, "review": review}


def parse_info(data) -> dict:
    i = (data or {}).get("instrumentInfo") or {}
    eps = i.get("eps") or {}
    return {
        "ins_code": str(i.get("insCode", "")),
        "symbol": clean_text(i.get("lVal18AFC")),
        "name": tidy_name(i.get("lVal30")),
        "isin": (i.get("cIsin") or "").strip(),
        "market": clean_text(i.get("flowTitle")),
        "board": clean_text(i.get("cgrValCotTitle")),
        "sector": clean_text((i.get("sector") or {}).get("lSecVal")),
        "shares": _int(i.get("zTitad")),
        "estimated_eps": _dec(eps.get("estimatedEPS")),
        "sector_pe": _dec(eps.get("sectorPE")),
    }


class PriceRow(NamedTuple):
    date: date
    close: Decimal
    last: Decimal
    first: Decimal
    high: Decimal
    low: Decimal
    prev: Decimal
    trades: int
    volume: int
    value: int


def _to_date(d):
    s = str(int(d))
    return date(int(s[:4]), int(s[4:6]), int(s[6:8]))


def parse_daily(data) -> list[PriceRow]:
    """closingPriceDaily -> PriceRow list (order kept: newest first as served)."""
    out = []
    for it in (data or {}).get("closingPriceDaily", []) or []:
        try:
            if not it.get("dEven"):
                continue
            out.append(PriceRow(
                date=_to_date(it["dEven"]),
                close=_dec(it["pClosing"]), last=_dec(it["pDrCotVal"]), first=_dec(it["priceFirst"]),
                high=_dec(it["priceMax"]), low=_dec(it["priceMin"]), prev=_dec(it["priceYesterday"]),
                trades=_int(it["zTotTran"]) or 0, volume=_int(it["qTotTran5J"]) or 0, value=_int(it["qTotCap"]) or 0,
            ))
        except (KeyError, ValueError, TypeError):
            log.warning("skipping malformed price row: %r", it)
    return out


# ---------------------------------------------------------------- corporate actions
def adjustment_events(rows, tol=Decimal("0.0005")) -> dict:
    """{date: factor} where TSETMC's base price (prev) differs from the previous close.

    `rows` ascending by date, any objects with .date/.close/.prev. factor = prev / previous_close:
    multiplying all EARLIER prices by it makes the series continuous (dividend, bonus shares, rights issue).
    """
    events, last_close = {}, None
    for r in rows:
        if last_close and r.prev and last_close > 0 and r.prev > 0:
            f = r.prev / last_close
            if abs(f - 1) > tol:
                events[r.date] = f
        if r.close and r.close > 0:
            last_close = r.close
    return events


def adjusted_closes(rows) -> dict:
    """{date: backward-adjusted close}; the latest prices stay as printed."""
    events = adjustment_events(rows)
    out, cum = {}, Decimal(1)
    for r in reversed(list(rows)):
        out[r.date] = r.close * cum
        if r.date in events:
            cum *= events[r.date]
    return out
