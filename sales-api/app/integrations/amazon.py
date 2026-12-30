"""Amazon Selling Partner API (Amazon channel, user 2026-12-17): orders and settlement reports, read-only.

Calls, nothing else (`REQUESTS`, refused before sending otherwise):

- `POST https://api.amazon.com/auth/o2/token` — Login with Amazon: the refresh token, client id and secret for an
  access token (an hour). Kept in memory until a minute before it expires; never logged.
- `GET /orders/v0/orders` — orders of a marketplace changed since a time (or created in a range), 100 a page, by
  `NextToken`. Amazon throttles it hard (about one call a minute after a burst of ~20): a 429 is `AmazonThrottled`,
  never retried here — the caller stops and resumes later.
- `GET /orders/v0/orders/{id}/orderItems` — an order's lines (about two calls a second).
- `GET /reports/2021-06-30/reports` — the settlement reports Amazon made (it lists about 90 days).
- `GET /reports/2021-06-30/documents/{id}` — a report's document: a short-lived https link, then the file itself
  (gzip when Amazon says so). No report is ever requested (`createReport`): Amazon makes settlement reports by itself.

Credentials (the app is a private developer app, self-authorized): the connection's `secret_name` (e.g.
SALES_SECRET_AMAZON) names three server variables, `<name>_CLIENT_ID`, `_CLIENT_SECRET`, `_REFRESH_TOKEN`. The host
must be the North America endpoint. No PII role: Amazon gives no buyer, and the ship-to is city, postal code,
province and country only — and only those keys are kept even if it ever gave more (`ORDER_KEYS`, `ADDRESS_KEYS`).
"""
from __future__ import annotations

import asyncio
import gzip
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol

import httpx

HOSTS = ("sellingpartnerapi-na.amazon.com",)
# The secret name is the prefix of these server variables (domain/connections.py read_only_apis() reads them too).
SECRET_PARTS = ("CLIENT_ID", "CLIENT_SECRET", "REFRESH_TOKEN")
TOKEN_URL = "https://api.amazon.com/auth/o2/token"
TIMEOUT = httpx.Timeout(60.0, connect=10.0)
RETRIES = 3            # a 5xx or a timeout is tried again, with a pause; a 429 never is
TOKEN_SLACK = 60
# The marketplace read (plan Q3: a constant until Amazon US comes): Amazon.ca.
MARKETPLACE_CA = "A2EUQ1WTGCTBG2"
MARKETPLACES = {MARKETPLACE_CA: "Amazon.ca"}
SETTLEMENT_REPORT = "GET_V2_SETTLEMENT_REPORT_DATA_FLAT_FILE_V2"
PAGE_SIZE = 100
REQUESTS = (re.compile(r"^/orders/v0/orders$"), re.compile(r"^/orders/v0/orders/[0-9A-Za-z-]+/orderItems$"),
            re.compile(r"^/reports/2021-06-30/reports$"), re.compile(r"^/reports/2021-06-30/documents/[\w.:-]+$"))

ORDER_KEYS = ("AmazonOrderId", "SellerOrderId", "PurchaseDate", "LastUpdateDate", "OrderStatus", "FulfillmentChannel",
              "SalesChannel", "OrderType", "OrderTotal", "NumberOfItemsShipped", "NumberOfItemsUnshipped",
              "ShipServiceLevel", "ShipmentServiceLevelCategory", "MarketplaceId", "IsBusinessOrder", "IsPrime",
              "IsReplacementOrder", "EarliestShipDate", "LatestShipDate", "PaymentMethod", "ShippingAddress")
ADDRESS_KEYS = ("City", "PostalCode", "StateOrRegion", "CountryCode")
ITEM_KEYS = ("OrderItemId", "ASIN", "SellerSKU", "Title", "QuantityOrdered", "QuantityShipped", "ItemPrice", "ItemTax",
             "ShippingPrice", "ShippingTax", "PromotionDiscount", "PromotionDiscountTax", "PromotionIds", "IsGift",
             "ConditionId")
REPORT_KEYS = ("reportId", "reportType", "processingStatus", "dataStartTime", "dataEndTime", "createdTime",
               "processingStartTime", "processingEndTime", "reportDocumentId", "marketplaceIds")


class AmazonError(Exception):
    """A call that did not succeed. Its text is safe to show."""


class AmazonAuthFailed(AmazonError):
    """Login with Amazon refused the credentials, or the app has no role for the call. Latches the connection."""


class AmazonThrottled(AmazonError):
    """Amazon's rate limit (HTTP 429): stop, resume on a later pass."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class AmazonRefused(AmazonError):
    """Refused before any request: not the Amazon host, a missing secret, or not one of the reads."""


@dataclass(frozen=True)
class OrdersPage:
    orders: list[dict[str, Any]]
    next_token: str | None


@dataclass(frozen=True)
class ReportsPage:
    reports: list[dict[str, Any]]
    next_token: str | None


class AmazonGateway(Protocol):
    async def test(self, conn: Any) -> dict[str, Any]: ...
    async def orders_page(self, conn: Any, *, updated_after: datetime | None = None, updated_before: datetime | None = None,
                          created_after: datetime | None = None, created_before: datetime | None = None,
                          next_token: str | None = None) -> OrdersPage: ...
    async def order_items(self, conn: Any, order_id: str) -> list[dict[str, Any]]: ...
    async def reports(self, conn: Any, *, created_since: datetime, next_token: str | None = None) -> ReportsPage: ...
    async def report_document(self, conn: Any, document_id: str) -> bytes: ...


READS = ("test", "orders_page", "order_items", "reports", "report_document")
WRITES: tuple[str, ...] = ()


def guarded(switch: str) -> dict[str, str]:
    return {m: switch for m in WRITES}  # nothing to guard: it never writes


def slim_order(o: dict[str, Any]) -> dict[str, Any]:
    out = {k: o[k] for k in ORDER_KEYS if k in o}
    if isinstance(out.get("ShippingAddress"), dict):
        out["ShippingAddress"] = {k: out["ShippingAddress"][k] for k in ADDRESS_KEYS if k in out["ShippingAddress"]}
    return out


def slim_item(i: dict[str, Any]) -> dict[str, Any]:
    return {k: i[k] for k in ITEM_KEYS if k in i}


def slim_report(r: dict[str, Any]) -> dict[str, Any]:
    return {k: r[k] for k in REPORT_KEYS if k in r}


def iso(t: datetime) -> str:
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _retry_after(r: httpx.Response) -> float | None:
    try:
        return float(r.headers.get("Retry-After") or "") or None
    except ValueError:
        return None


class HttpAmazon:
    def __init__(self, *, secret: Callable[[str], str | None], transport: httpx.AsyncBaseTransport | None = None,
                 sleep: Callable[[float], Any] = asyncio.sleep, clock: Callable[[], float] = time.monotonic) -> None:
        self.secret = secret
        self.transport = transport
        self.sleep = sleep
        self.clock = clock
        self._tokens: dict[str, tuple[str, float]] = {}  # client id → (token, valid until)

    @staticmethod
    def _host(conn: Any) -> str:
        host = (getattr(conn, "host", None) or "").strip().lower()
        if host not in HOSTS:
            raise AmazonRefused(f"the host must be {HOSTS[0]}")
        return host

    def _credentials(self, conn: Any) -> tuple[str, str, str]:
        name = (getattr(conn, "secret_name", None) or "").strip()
        if not name:
            raise AmazonRefused("no secret name: set it to the variables' prefix, e.g. SALES_SECRET_AMAZON")
        values = [self.secret(f"{name}_{part}") for part in SECRET_PARTS]
        if not all(values):
            raise AmazonRefused(f"no credentials: set {name}_CLIENT_ID, _CLIENT_SECRET and _REFRESH_TOKEN in the server "
                                "environment")
        return values[0], values[1], values[2]  # type: ignore[return-value]

    async def _send(self, c: httpx.AsyncClient, method: str, url: str, **kw: Any) -> httpx.Response:
        r: httpx.Response | None = None
        for attempt in range(RETRIES + 1):
            try:
                r = await c.request(method, url, **kw)
            except httpx.TimeoutException as e:
                if attempt == RETRIES:
                    raise AmazonError(readable(e)) from e
                await self.sleep(2.0 * (attempt + 1))
                continue
            except httpx.HTTPError as e:
                raise AmazonError(readable(e)) from e
            if r.status_code == 429:
                raise AmazonThrottled("Amazon's rate limit was reached (HTTP 429); the next pass goes on", _retry_after(r))
            if r.status_code < 500 or attempt == RETRIES:
                break
            await self.sleep(2.0 * (attempt + 1))
        assert r is not None
        return r

    async def _token(self, c: httpx.AsyncClient, conn: Any) -> str:
        client_id, client_secret, refresh = self._credentials(conn)
        kept = self._tokens.get(client_id)
        if kept and kept[1] > self.clock():
            return kept[0]
        r = await self._send(c, "POST", TOKEN_URL, data={"grant_type": "refresh_token", "refresh_token": refresh,
                                                         "client_id": client_id, "client_secret": client_secret})
        if r.status_code in (400, 401, 403):
            code = ""
            try:
                code = str(r.json().get("error") or "")
            except ValueError:
                pass
            raise AmazonAuthFailed(f"Login with Amazon refused the credentials ({code or f'HTTP {r.status_code}'})")
        if r.status_code != 200:
            raise AmazonError(f"Login with Amazon answered HTTP {r.status_code}")
        try:
            data = r.json()
            token, ttl = str(data["access_token"]), int(data.get("expires_in") or 0)
        except (ValueError, KeyError, TypeError) as e:
            raise AmazonError("Login with Amazon's answer had no token") from e
        self._tokens[client_id] = (token, self.clock() + max(ttl - TOKEN_SLACK, 0))
        return token

    async def _get(self, conn: Any, path: str, params: dict[str, Any]) -> dict[str, Any]:
        if not any(p.match(path) for p in REQUESTS):  # never anything that could change the account
            raise AmazonRefused(f"GET {path} is not one of the reads")
        host = self._host(conn)
        async with httpx.AsyncClient(transport=self.transport, timeout=TIMEOUT) as c:
            token = await self._token(c, conn)
            r = await self._send(c, "GET", f"https://{host}{path}", params=params,
                                 headers={"x-amz-access-token": token, "Accept": "application/json"})
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code == 200 and isinstance(data, dict):
            return data
        errors = data.get("errors") if isinstance(data, dict) else None
        first = errors[0] if isinstance(errors, list) and errors and isinstance(errors[0], dict) else {}
        what = f"{first.get('code') or f'HTTP {r.status_code}'}: {first.get('message') or 'no detail'}"
        if r.status_code in (401, 403):
            raise AmazonAuthFailed(f"Amazon refused GET {path} ({what}). Check the app's roles in Seller Central "
                                   "(Develop Apps) and the refresh token")
        if 400 <= r.status_code < 500:
            raise AmazonError(f"Amazon refused GET {path} ({what})")
        raise AmazonError(f"Amazon answered HTTP {r.status_code}")

    async def test(self, conn: Any) -> dict[str, Any]:
        """The token and one read of what the connection reads: a settlements connection lists one settlement report,
        an orders connection one order."""
        seen = {"host": self._host(conn), "login": "accepted", "marketplace": MARKETPLACES[MARKETPLACE_CA]}
        if getattr(conn, "kind", None) == "AMAZON_SETTLEMENT":
            data = await self._get(conn, "/reports/2021-06-30/reports", {"reportTypes": SETTLEMENT_REPORT, "pageSize": 1})
            return {**seen, "reports_seen": len(data.get("reports") or [])}
        data = await self._get(conn, "/orders/v0/orders", {"MarketplaceIds": MARKETPLACE_CA, "MaxResultsPerPage": 1,
                                                           "CreatedAfter": "2024-12-20T00:00:00Z"})
        return {**seen, "orders_seen": len((data.get("payload") or {}).get("Orders") or [])}

    async def orders_page(self, conn: Any, *, updated_after: datetime | None = None, updated_before: datetime | None = None,
                          created_after: datetime | None = None, created_before: datetime | None = None,
                          next_token: str | None = None) -> OrdersPage:
        params: dict[str, Any] = {"MarketplaceIds": MARKETPLACE_CA, "MaxResultsPerPage": PAGE_SIZE}
        if next_token:
            params["NextToken"] = next_token
        elif updated_after is not None:
            params["LastUpdatedAfter"] = iso(updated_after)
            if updated_before is not None:
                params["LastUpdatedBefore"] = iso(updated_before)
        elif created_after is not None:
            params["CreatedAfter"] = iso(created_after)
            if created_before is not None:
                params["CreatedBefore"] = iso(created_before)
        else:
            raise AmazonRefused("an orders read needs a start time")
        payload = (await self._get(conn, "/orders/v0/orders", params)).get("payload") or {}
        return OrdersPage([slim_order(o) for o in payload.get("Orders") or [] if isinstance(o, dict)],
                          payload.get("NextToken") or None)

    async def order_items(self, conn: Any, order_id: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        token: str | None = None
        while True:
            payload = (await self._get(conn, f"/orders/v0/orders/{order_id}/orderItems",
                                       {"NextToken": token} if token else {})).get("payload") or {}
            items += [slim_item(i) for i in payload.get("OrderItems") or [] if isinstance(i, dict)]
            token = payload.get("NextToken") or None
            if not token:
                return items

    async def reports(self, conn: Any, *, created_since: datetime, next_token: str | None = None) -> ReportsPage:
        params: dict[str, Any] = ({"nextToken": next_token} if next_token else
                                  {"reportTypes": SETTLEMENT_REPORT, "processingStatuses": "DONE", "pageSize": 100,
                                   "createdSince": iso(created_since)})
        data = await self._get(conn, "/reports/2021-06-30/reports", params)
        return ReportsPage([slim_report(r) for r in data.get("reports") or [] if isinstance(r, dict)],
                           data.get("nextToken") or None)

    async def report_document(self, conn: Any, document_id: str) -> bytes:
        doc = await self._get(conn, f"/reports/2021-06-30/documents/{document_id}", {})
        url = str(doc.get("url") or "")
        if not url.startswith("https://"):
            raise AmazonError("the report document has no https link")
        async with httpx.AsyncClient(transport=self.transport, timeout=TIMEOUT) as c:
            r = await self._send(c, "GET", url)  # a pre-signed link: no token goes with it
        if r.status_code != 200:
            raise AmazonError(f"the report document's link answered HTTP {r.status_code}")
        data = r.content
        return gzip.decompress(data) if str(doc.get("compressionAlgorithm") or "").upper() == "GZIP" else data


def readable(e: BaseException) -> str:
    if isinstance(e, AmazonError):
        return str(e)
    if isinstance(e, httpx.TimeoutException):
        return "Amazon did not answer in time."
    if isinstance(e, httpx.ConnectError):
        return "Amazon could not be reached."
    return f"The Amazon request failed ({type(e).__name__})."


def summary(method: str, args: tuple, kwargs: dict) -> dict[str, Any]:
    conn = args[0] if args else kwargs.get("conn")
    return {"connection": getattr(conn, "id", None)}


def _when(v: Any) -> datetime:
    return datetime.fromisoformat(str(v).replace("Z", "+00:00"))


@dataclass
class FakeAmazon:
    """In memory for tests: the marketplace's orders (as getOrders gives them, in the order stored — not sorted), their
    items, the settlement reports and their documents. Records every call; `throttle` makes a method raise 429 after
    that many calls of it (counted over the fake's life); `fail` raises once per call."""
    orders: list[dict[str, Any]] = field(default_factory=list)
    items: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    report_list: list[dict[str, Any]] = field(default_factory=list)
    documents: dict[str, bytes] = field(default_factory=dict)
    calls: list[tuple[str, Any]] = field(default_factory=list)
    fail: dict[str, BaseException] = field(default_factory=dict)
    throttle: dict[str, int] = field(default_factory=dict)
    page_size: int = PAGE_SIZE

    def _count(self, method: str) -> None:
        self.calls.append((method, None))
        if method in self.fail:
            raise self.fail[method]
        if method in self.throttle and sum(1 for m, _ in self.calls if m == method) > self.throttle[method]:
            raise AmazonThrottled("Amazon's rate limit was reached (HTTP 429); the next pass goes on")

    async def test(self, conn: Any) -> dict[str, Any]:
        self._count("test")
        seen = {"host": getattr(conn, "host", None), "login": "accepted", "marketplace": "Amazon.ca"}
        if getattr(conn, "kind", None) == "AMAZON_SETTLEMENT":
            return {**seen, "reports_seen": min(len(self.report_list), 1)}
        return {**seen, "orders_seen": min(len(self.orders), 1)}

    async def orders_page(self, conn: Any, *, updated_after: datetime | None = None, updated_before: datetime | None = None,
                          created_after: datetime | None = None, created_before: datetime | None = None,
                          next_token: str | None = None) -> OrdersPage:
        self._count("orders_page")
        if next_token:
            key, start = next_token.rsplit("|", 1)
            after_kind, after = key.split("=", 1)
            after, _, before = after.partition(";")
            pick = self._pick(after_kind, _when(after), _when(before) if before else None)
            begin = int(start)
        else:
            kind = "u" if updated_after is not None else "c"
            after = updated_after if updated_after is not None else created_after
            before = updated_before if updated_after is not None else created_before
            if after is None:
                raise AmazonRefused("an orders read needs a start time")
            pick = self._pick(kind, after, before)
            key = f"{kind}={iso(after)};{iso(before) if before else ''}"
            begin = 0
        page = pick[begin:begin + self.page_size]
        nxt = f"{key}|{begin + self.page_size}" if begin + self.page_size < len(pick) else None
        return OrdersPage([slim_order(o) for o in page], nxt)

    def _pick(self, kind: str, after: datetime, before: datetime | None) -> list[dict[str, Any]]:
        field_ = "LastUpdateDate" if kind == "u" else "PurchaseDate"
        return [o for o in self.orders if _when(o[field_]) >= after and (before is None or _when(o[field_]) < before)]

    async def order_items(self, conn: Any, order_id: str) -> list[dict[str, Any]]:
        self._count("order_items")
        return [slim_item(i) for i in self.items.get(order_id, [])]

    async def reports(self, conn: Any, *, created_since: datetime, next_token: str | None = None) -> ReportsPage:
        self._count("reports")
        return ReportsPage([slim_report(r) for r in self.report_list if _when(r["createdTime"]) >= created_since], None)

    async def report_document(self, conn: Any, document_id: str) -> bytes:
        self._count("report_document")
        return self.documents[document_id]
