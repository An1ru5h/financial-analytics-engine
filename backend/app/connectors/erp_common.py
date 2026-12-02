"""Pieces shared by the ERP ledger connectors (Sage Intacct, Business Central,
SAP Business One, SAP S/4HANA)."""
from __future__ import annotations

import ipaddress
import re
import socket
from datetime import date
from typing import Dict, Iterable, Optional
from urllib.parse import urlparse

from app.connectors.posting_ledger import PNL_SECTION, normalise_type, type_from_name, type_from_number
from app.core.config import settings


class ErpError(RuntimeError):
    pass


def num(v) -> float:
    try:
        return float(v) if v not in (None, "") else 0.0
    except (TypeError, ValueError):
        return 0.0


def customer_server_url(raw: str, what: str) -> str:
    """A customer-hosted ERP address. HTTPS only. On the hosted service it must
    resolve to a public address, so the field can't be used to reach Sidwell's
    own network; a private deployment may point at its own LAN."""
    url = (raw or "").strip().rstrip("/")
    p = urlparse(url)
    if p.scheme != "https" or not p.hostname:
        raise ErpError(f"The {what} address must start with https://.")
    if not settings.is_private:
        try:
            addrs = {ai[4][0] for ai in socket.getaddrinfo(p.hostname, p.port or 443)}
        except socket.gaierror:
            raise ErpError(f"Couldn't find the {what} server {p.hostname}.")
        for a in addrs:
            ip = ipaddress.ip_address(a.split("%")[0])
            if not ip.is_global:
                raise ErpError(f"The {what} server must be reachable on the public internet. "
                               "Run Sidwell in your own environment to connect to a server on your network.")
    return url


def _spaced(raw: Optional[str]) -> Optional[str]:
    """'CostOfGoodsSold' -> 'Cost Of Goods Sold'."""
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", raw) if raw else raw


def resolve_type(candidates: Iterable[Optional[str]], number: Optional[str], name: Optional[str]) -> Optional[str]:
    """The first candidate Sidwell recognises, else a guess from the name, then
    from the account number. Returns one of posting_ledger.TYPES or None."""
    for c in candidates:
        t = normalise_type(_spaced(c))
        if t:
            return t
    return type_from_name(name) or type_from_number(number, name)


def fy_start(as_of: date, start_month: int) -> date:
    year = as_of.year if as_of.month >= start_month else as_of.year - 1
    return date(year, start_month, 1)


def balances_with_retained_earnings(lines: Iterable[dict], as_of: date, fy_begin: date,
                                    accounts: Dict[str, dict]) -> Dict[str, float]:
    """Debit-minus-credit per account to `as_of`, from posting lines
    ({account_id, txn_date, debit, credit}), with P&L from before the current
    fiscal year moved into retained earnings -- the way the ERP's own trial
    balance shows it. Where the books already ran a year-end close the amount
    moved is zero; where no retained-earnings account is found nothing moves."""
    out: Dict[str, float] = {}
    prior_pnl: Dict[str, float] = {}
    begin = fy_begin.isoformat()
    for ln in lines:
        aid = str(ln["account_id"])
        amt = num(ln.get("debit")) - num(ln.get("credit"))
        out[aid] = out.get(aid, 0.0) + amt
        if (ln.get("txn_date") or "") < begin and (accounts.get(aid) or {}).get("account_type") in PNL_SECTION:
            prior_pnl[aid] = prior_pnl.get(aid, 0.0) + amt
    re_id = next((a["id"] for a in accounts.values() if a.get("account_type") == "Equity"
                  and re.search(r"retained", a.get("name") or "", re.I)), None)
    if re_id and prior_pnl:
        for aid, amt in prior_pnl.items():
            out[aid] -= amt
            out[re_id] = out.get(re_id, 0.0) + amt
    return {k: round(v, 2) for k, v in out.items()}
