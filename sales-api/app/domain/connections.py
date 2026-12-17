"""Rules of the connection configuration (design §3.1, §4.3)."""
from __future__ import annotations

from typing import Any

from app.platform.errors import InvalidInput

# An SFTP connection needs these (an empty one is useless); its folders by what it may do.
SFTP_REQUIRED = ("host", "username", "secret_name")



def read_only_gateways() -> dict[str, tuple[str, tuple[str, ...], str]]:
    """The payment gateways a connection reads: kind → (its label in a message, its hosts, the host error code)."""
    from app.integrations import authorize_net, paypal  # the hosts are the clients' own
    return {"AUTHORIZE_NET": ("an Authorize.Net", authorize_net.HOSTS, "connection.authorize_net_host"),
            "PAYPAL": ("a PayPal", paypal.HOSTS, "connection.paypal_host")}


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
    elif values.get("kind") == "AMAZON":
        if not values.get("partner_code"):
            raise InvalidInput("connection.field_required", "partner_code is required for an AMAZON connection",
                               {"field": "partner_code"})
    elif values.get("partner_code"):
        raise InvalidInput("connection.partner_shopify_only",
                           "partner_code is for SHOPIFY and AMAZON connections only; an SFTP channel's partner comes from "
                           "each file", {"field": "partner_code"})
    # Amazon (2026-12-17): its orders (AMAZON) and its settlement reports (AMAZON_SETTLEMENT), read-only, through the
    # Selling Partner API's North America host. The secret name is the prefix of the three server variables
    # (<name>_CLIENT_ID, _CLIENT_SECRET, _REFRESH_TOKEN); there is no user name, folder or host key.
    if values.get("kind") in ("AMAZON", "AMAZON_SETTLEMENT"):
        from app.integrations.amazon import HOSTS as AMAZON_HOSTS
        if str(values.get("host") or "").strip().lower() not in AMAZON_HOSTS:
            raise InvalidInput("connection.amazon_host", f"host must be {AMAZON_HOSTS[0]}", {"field": "host"})
        if not values.get("secret_name"):
            raise InvalidInput("connection.field_required", "secret_name is required for an Amazon connection",
                               {"field": "secret_name"})
        if values.get("can_write"):
            raise InvalidInput("connection.read_only_kind", "an Amazon connection only reads: Write stays off",
                               {"field": "can_write"})
        for field in ("host_key", "inbound_folder", "outbound_folder", "processed_folder", "error_folder"):
            if values.get(field):
                raise InvalidInput("connection.not_for_kind", f"{field} must be empty for an Amazon connection. Keys "
                                   "never go in the CSV; put them in the server environment under secret_name.",
                                   {"field": field})
    # A payment gateway (Finance: Authorize.Net 2026-11-17, PayPal 2026-11-19): its reporting API only. The
    # user name is its login id (Authorize.Net's API Login ID, PayPal's Client ID), the secret its key (Transaction
    # Key, Secret) in the server environment; it never writes, and has no folder or host key.
    gateway = read_only_gateways().get(str(values.get("kind") or ""))
    if gateway is not None:
        label, hosts, host_code = gateway
        if str(values.get("host") or "").strip().lower() not in hosts:
            raise InvalidInput(host_code, f"host must be {hosts[0]} (or {hosts[1]})", {"field": "host"})
        for field in ("username", "secret_name"):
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


AMAZON_SECRET_PARTS = ("CLIENT_ID", "CLIENT_SECRET", "REFRESH_TOKEN")


def secret_variables(kind: str | None, secret_name: str | None) -> tuple[str, ...]:
    """The server variables a connection's secret name stands for: the name itself, or for Amazon the prefix of its
    three (<name>_CLIENT_ID, _CLIENT_SECRET, _REFRESH_TOKEN). The one answer for the page's "secret present" and the
    client that reads them."""
    name = (secret_name or "").strip()
    if not name:
        return ()
    if kind in ("AMAZON", "AMAZON_SETTLEMENT"):
        return tuple(f"{name}_{part}" for part in AMAZON_SECRET_PARTS)
    return (name,)
