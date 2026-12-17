"""Rules of the connection configuration (design §3.1, §4.3)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.domain.config import STORE_KINDS
from app.platform.errors import InvalidInput

# An SFTP connection needs these (an empty one is useless); its folders by what it may do.
SFTP_REQUIRED = ("host", "username", "secret_name")



@dataclass(frozen=True)
class ReadOnlyApi:
    """A read-only reporting API a connection reads (Finance's payment gateways, Amazon's Selling Partner API)."""
    label: str                          # in a message: "a PayPal connection"
    hosts: tuple[str, ...]              # the clients' own (production first)
    host_code: str                      # the error code of a wrong host
    login: bool = True                  # the user name is its login id (Authorize.Net's API Login ID, PayPal's Client ID)
    secret_parts: tuple[str, ...] = ()  # the secret name is the prefix of these server variables (none: the name itself)


AMAZON_SECRET_PARTS = ("CLIENT_ID", "CLIENT_SECRET", "REFRESH_TOKEN")


def read_only_apis() -> dict[str, ReadOnlyApi]:
    """kind → the read-only API it reads. Amazon (2026-12-17): its orders (AMAZON, a store: it names its partner) and
    its settlement reports (AMAZON_SETTLEMENT); no user name — the secret name is the prefix of its three variables."""
    from app.integrations import amazon, authorize_net, paypal  # the hosts are the clients' own
    sp_api = ReadOnlyApi("an Amazon", tuple(amazon.HOSTS), "connection.amazon_host", login=False,
                         secret_parts=AMAZON_SECRET_PARTS)
    return {"AUTHORIZE_NET": ReadOnlyApi("an Authorize.Net", tuple(authorize_net.HOSTS), "connection.authorize_net_host"),
            "PAYPAL": ReadOnlyApi("a PayPal", tuple(paypal.HOSTS), "connection.paypal_host"),
            "AMAZON": sp_api, "AMAZON_SETTLEMENT": sp_api}


def _same_folder(a: Any, b: Any) -> bool:
    return "/" + str(a or "").strip().strip("/") == "/" + str(b or "").strip().strip("/")


def check_connection(values: dict[str, Any]) -> None:
    if values.get("kind") == "SFTP":
        for field in SFTP_REQUIRED:
            if not values.get(field):
                raise InvalidInput("connection.field_required", f"{field} is required for an SFTP connection",
                                   {"field": field})
        # Reading has its folder, its archive (after-read Move) and its error folder; writing has one folder.
        if values.get("can_read", True) and not values.get("inbound_folder"):
            raise InvalidInput("connection.field_required", "a read folder is required to read this connection",
                               {"field": "inbound_folder"})
        if values.get("can_write") and not values.get("outbound_folder"):
            raise InvalidInput("connection.field_required", "a write folder is required to write to this connection",
                               {"field": "outbound_folder"})
        for field in ("inbound_folder", "processed_folder", "error_folder"):
            if values.get(field) and values.get("outbound_folder") and _same_folder(values[field], values["outbound_folder"]):
                raise InvalidInput("connection.folder_is_write_folder",
                                   "the read, archive and error folders must not be the write folder: Sales would read "
                                   "its own files back, or the partner would read what Sales moved there", {"field": field})
    # A host key is pinned for SFTP only; for SHOPIFY the field must stay
    # empty (a token put there by mistake must never be stored). The message
    # never repeats the value.
    if values.get("kind") == "SHOPIFY" and values.get("host_key"):
        raise InvalidInput("connection.host_key_not_for_shopify",
                           "host_key must be empty for a SHOPIFY connection. Passwords and tokens never go in "
                           "the CSV; put them in the server environment under secret_name.",
                           {"field": "host_key"})
    # A Shopify channel names its store, API version and partner (option 1,
    # 2026-10-29); an SFTP channel takes its partner from each file.
    if values.get("kind") == "SHOPIFY":
        host = str(values.get("host") or "").strip().lower()
        if not host.endswith(".myshopify.com"):
            raise InvalidInput("connection.shopify_host", "host must be the store's <name>.myshopify.com address",
                               {"field": "host"})
        for field in ("api_version", "partner_code"):
            if not values.get(field):
                raise InvalidInput("connection.field_required", f"{field} is required for a SHOPIFY connection",
                                   {"field": field})
    elif values.get("kind") in STORE_KINDS:  # another store (Amazon): its orders are one partner's
        if not values.get("partner_code"):
            raise InvalidInput("connection.field_required", f"partner_code is required for a {values['kind']} connection",
                               {"field": "partner_code"})
    elif values.get("partner_code"):
        raise InvalidInput("connection.partner_shopify_only",
                           f"partner_code is for a store's connection only ({', '.join(STORE_KINDS)}); an SFTP channel's "
                           "partner comes from each file", {"field": "partner_code"})
    # A read-only API (payment gateways: Authorize.Net 2026-11-17, PayPal 2026-11-19; Amazon 2026-12-17): its
    # reporting API only. The user name is its login id where it has one, the secret its key (or the prefix of its
    # keys) in the server environment; it never writes, and has no folder or host key.
    api = read_only_apis().get(str(values.get("kind") or ""))
    if api is not None:
        label, hosts = api.label, api.hosts
        if str(values.get("host") or "").strip().lower() not in hosts:
            raise InvalidInput(api.host_code, f"host must be {' (or '.join(hosts)}{')' * (len(hosts) - 1)}",
                               {"field": "host"})
        for field in (("username", "secret_name") if api.login else ("secret_name",)):
            if not values.get(field):
                raise InvalidInput("connection.field_required", f"{field} is required for {label} connection",
                                   {"field": field})
        if values.get("can_write"):
            raise InvalidInput("connection.read_only_kind", f"{label} connection only reads: Write stays off",
                               {"field": "can_write"})
        for field in ("host_key", "inbound_folder", "outbound_folder", "processed_folder", "error_folder"):
            if values.get(field):
                raise InvalidInput("connection.not_for_kind", f"{field} must be empty for {label} connection. "
                                   "Passwords and keys never go in the CSV; put them in the server environment under "
                                   "secret_name.", {"field": field})
    # After-read Move needs somewhere to move to (FR-OB-74).
    if values.get("after_read") == "MOVE" and not values.get("processed_folder"):
        raise InvalidInput("connection.field_required", "an archive folder is required when after-read is Move",
                           {"field": "processed_folder"})


def secret_variables(kind: str | None, secret_name: str | None) -> tuple[str, ...]:
    """The server variables a connection's secret name stands for: the name itself, or — a read-only API whose secret
    is a prefix (Amazon) — <name>_<part> for each of its parts. The one answer for the page's "secret present" and the
    client that reads them."""
    name = (secret_name or "").strip()
    if not name:
        return ()
    api = read_only_apis().get(kind or "")
    return tuple(f"{name}_{part}" for part in api.secret_parts) if api and api.secret_parts else (name,)
