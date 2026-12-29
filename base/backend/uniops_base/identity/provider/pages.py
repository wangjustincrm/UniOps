"""The provider's pages and the pieces its endpoints share (DIP D2, 2026-12-24): the HTML page and the sign-in page,
the cookies, the form's content type, the one-parameter rule and the person lookup. Moved unchanged from endpoints.py,
whose helpers the step modules (password, second step, change, links, logout) reached for privately through lazy
imports; they import this module instead, which imports none of them."""
from __future__ import annotations

import html
from typing import Any
from urllib.parse import urlencode

from fastapi.responses import HTMLResponse, Response
from sqlalchemy import text

LOCKED = "Too many attempts. Try again later or ask an administrator."
IDP_COOKIE = "__Host-idp"
IDP_CSRF_COOKIE = "__Host-idp-csrf"
FORM = "application/x-www-form-urlencoded"
# by login first (unique), else by an e-mail that only one person has
FIND_PERSON = text("""SELECT u.user_id, u.display_name, u.email, u.active, u.ask_sign_in_code, c.password_hash,
    lower(u.login) = lower(:name) AS by_login
FROM identity_users u LEFT JOIN identity_credentials c ON c.user_id = u.user_id
WHERE lower(u.login) = lower(:name) OR lower(u.email) = lower(:name) ORDER BY by_login DESC LIMIT 2""")


def single(items: Any) -> tuple[dict[str, str], bool]:
    """The parameters, and whether one was given twice (RFC 6749 §3.1: refused; which value would count is not
    something to guess)."""
    out: dict[str, str] = {}
    repeated = False
    for k, v in items:
        repeated = repeated or k in out
        out.setdefault(k, v)
    return out, repeated


def set_cookie(res: Response, name: str, value: str, max_age: int, *, samesite: str) -> None:
    res.set_cookie(name, value, max_age=max_age, path="/", secure=True, httponly=True, samesite=samesite)


_STYLE = ("body{font-family:system-ui,sans-serif;background:#f5f6f8;color:#1f2933;margin:0}"
          "main{max-width:360px;margin:12vh auto;background:#fff;border:1px solid #dde1e6;border-radius:8px;"
          "padding:28px}h1{font-size:20px;margin:0 0 16px}label{display:block;font-size:14px;margin:12px 0 4px}"
          "input{width:100%;box-sizing:border-box;padding:8px;border:1px solid #c1c7cd;border-radius:4px;"
          "font-size:14px}button{margin-top:20px;width:100%;padding:9px;border:0;border-radius:4px;"
          "background:#0f62fe;color:#fff;font-size:14px;cursor:pointer}.err{color:#a2191f;font-size:14px}"
          "p{font-size:14px}button.secondary{background:#fff;color:#0f62fe;border:1px solid #0f62fe}")


_PAGE_HEADERS = {"Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin",
                 "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'"}


def page(title: str, body: str, *, status: int = 200) -> HTMLResponse:
    t = html.escape(title)
    return HTMLResponse("<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' "
                        f"content='width=device-width, initial-scale=1'><title>{t}</title><style>{_STYLE}</style>"
                        f"</head><body><main><h1>{t}</h1>{body}</main></body></html>",
                        status_code=status, headers=dict(_PAGE_HEADERS))


def login_page(prefix: str, client_name: str, params: dict[str, str], csrf: str, *, error: str | None,
                form_action: str, login: str = "", status: int = 200) -> HTMLResponse:
    e = html.escape
    body = (f"<p>to {e(client_name)}</p>"
            + (f"<p class='err' role='alert'>{e(error)}</p>" if error else "")
            + f"<form method='post' action='{e(prefix)}/login'>"
            f"<input type='hidden' name='csrf' value='{e(csrf)}'>"
            f"<input type='hidden' name='authorize' value='{e(urlencode(params))}'>"
            f"<label for='login'>Email or user name</label><input id='login' name='login' value='{e(login)}' "
            "autocomplete='username' required autofocus>"
            "<label for='password'>Password</label><input id='password' name='password' type='password' "
            "autocomplete='current-password' required>"
            "<button type='submit'>Sign in</button></form>"
            f"<p><a href='{e(prefix)}/forgot?{e(urlencode(params))}'>Forgot password?</a></p>")
    res = page("Sign in", body, status=status)
    res.headers["Content-Security-Policy"] += f"; form-action {form_action}"
    return res


__all__ = ["FIND_PERSON", "FORM", "IDP_COOKIE", "IDP_CSRF_COOKIE", "LOCKED", "login_page", "page", "set_cookie", "single"]
