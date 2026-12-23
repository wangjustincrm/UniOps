"""Sensitive fields (personal data a page shows but should not hand out whole): masked in every answer, shown whole
only by a reveal (the "eye") to whom holds the model's reveal permission, and never stored masked.

A model declares them once (`declare(Model, {path: kind}, reveal=permission)`); a path is a column ("email"), a key
inside a JSON column ("ship_to.phone"), or that key at any depth of one ("steps.**.external": masked wherever it is
sent or logged; it has no single value, so it is not itself revealed or restored). From that one declaration:
- a read schema of the model (`MaskedRead`, `masks = Model`) answers every request with the paths masked: JSON
  serialization only, so server code (`model_dump()`, the ORM row) always has the real value;
- an audit trail's before / after of the model's table is masked by the same paths (`mask_change`), old rows too;
- a list's /meta says which paths are sensitive and whether this person may reveal them; the reveal route
  (crud_router) answers one path's real value, through the record's read contract, logged without the value;
- a write that sends a value back as it was read (masked) keeps the stored one (`restore`); a masked-looking value
  that is not the stored one's mask is refused (422 sensitive.masked_value), so bullets are never stored.

Kinds: phone ("••• ••• 1234"), email ("j•••@d•••.com"), text (each word's first letter), address (a dict: the city,
province, country and the postal code's first three kept; the rest masked), free_text (only the emails and phones
inside it masked). In free text a phone is a run of at least FREE_TEXT_PHONE_DIGITS (10) digits: a 7-digit local
number ("call 555-1234") stays as written, since a lower bound would also mask dates and amounts ("2026-11-20").

A stored value is outside input (another system's data): a bullet in it means nothing. A value is taken as already masked only
when it is exactly the shape its kind's mask has (MASKED below), so masking twice (an audit side masked by its
service and again by its schema) gives the same answer, and a stored "•555-123-4567" is still masked."""
from __future__ import annotations

import copy
import re
from collections.abc import Callable, Mapping
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, PrivateAttr, SerializationInfo, SerializerFunctionWrapHandler, model_serializer

from uniops_base.errors import InvalidInput

Kind = Literal["phone", "email", "text", "address", "free_text"]
KINDS: tuple[str, ...] = ("phone", "email", "text", "address", "free_text")
BULLET = "•"
FREE_TEXT_PHONE_DIGITS = 10
ADDRESS_KEPT = frozenset({"city", "province", "province_code", "country", "country_code"})
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# A phone in words: digits with spaces, dots, dashes (en / em too), slashes or brackets between; a letter may touch it
# ("Ph4165551234", "4165551234ext"). At least FREE_TEXT_PHONE_DIGITS digits, and never a date (DATE: kept as written).
PHONE = re.compile(r"(?<!\d)\+?\d[\d\s().\-/\u2013\u2014]{5,}\d(?!\d)")
DATE = re.compile(r"(?<!\d)(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{4})(?!\d)")
# A mask inside free text (an email's or a phone's): what a write may not bring unless the stored text had it there.
MASK_IN_TEXT = re.compile(r"[^\s@•]?•{3}@[^\s@•]?•{3}(?:\.[^\s@•.]+)?|•{3} •{3} \d{4}")
# The exact shape of each kind's mask: only such a value is left as it is (masking is idempotent, nothing else).
MASKED = {
    "phone": re.compile(r"•{3}(?: •{3} \d{4})?"),
    "email": re.compile(r"[^\s@•]?•{3}(?:@[^\s@•]?•{3}(?:\.[^\s@•.]+)?)?"),
    "text": re.compile(r"[^\s•]?•{3}(?: [^\s•]?•{3})*"),
    "zip": re.compile(r"[^•]{0,3} •{3}"),
}

# table name -> the model declaring sensitive paths (the audit trail names a row by its table)
_BY_TABLE: dict[str, type] = {}


def declare(model: type, paths: Mapping[str, str], *, reveal: str) -> None:
    """The model's sensitive paths and the permission that reveals them (its readers may see the masks)."""
    bad = {p: k for p, k in paths.items() if k not in KINDS or not p or p.replace(".**.", ".").count(".") > 1}
    if bad:
        raise TypeError(f"{model.__name__}: sensitive paths {bad}: a column or column.key, of kind {KINDS}")
    columns = set(model.__table__.columns.keys())
    stray = sorted({p.split(".")[0] for p in paths} - columns)
    if stray:
        raise TypeError(f"{model.__name__}: sensitive paths name no column: {stray}")
    model.__sensitive__ = dict(paths)
    model.__reveal__ = reveal
    _BY_TABLE[model.__tablename__] = model


def sensitive_of(model: type | None) -> Mapping[str, str]:
    return getattr(model, "__sensitive__", {}) if model is not None else {}


def reveal_permission_of(model: type) -> str | None:
    return getattr(model, "__reveal__", None)


# ── masks ────────────────────────────────────────────────────────────────────
def _phone(v: str) -> str:
    digits = re.sub(r"\D", "", v)
    return f"{BULLET * 3} {BULLET * 3} {digits[-4:]}" if len(digits) >= 7 else BULLET * 3


def _email(v: str) -> str:
    local, at, domain = v.partition("@")
    if not at:
        return _text(v)
    labels = domain.split(".")
    tld = labels[-1] if len(labels) > 1 else ""
    return f"{local[:1]}{BULLET * 3}@{domain[:1]}{BULLET * 3}" + (f".{tld}" if tld else "")


def _text(v: str) -> str:
    return " ".join(w[:1] + BULLET * 3 for w in v.split())


def _address(v: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, x in v.items():
        if not isinstance(x, str) or not x or k in ADDRESS_KEPT:
            out[k] = x
        elif k == "zip":
            out[k] = x if MASKED["zip"].fullmatch(x) else f"{x[:3]} {BULLET * 3}"
        elif k == "phone":
            out[k] = mask("phone", x)
        else:
            out[k] = mask("text", x)
    return out


def _phone_spans(v: str) -> list[tuple[int, int]]:
    """Where the phones are in free text: runs of FREE_TEXT_PHONE_DIGITS digits or more, dates set aside first (their
    digits read as letters, so a run stops at them and "2026-11-20 416-555-0177" still finds the phone)."""
    shielded = DATE.sub(lambda m: re.sub(r"\d", "D", m.group(0)), v)
    return [m.span() for m in PHONE.finditer(shielded) if len(re.sub(r"\D", "", m.group(0))) >= FREE_TEXT_PHONE_DIGITS]


def _free_text(v: str) -> str:
    v = EMAIL.sub(lambda m: _email(m.group(0)), v)
    out, at = [], 0
    for start, end in _phone_spans(v):
        out += [v[at:start], _phone(v[start:end])]
        at = end
    return "".join(out) + v[at:]


def mask(kind: str, value: Any) -> Any:
    """The value as an answer shows it. Idempotent: a masked value stays as it is."""
    if value is None or value == "":
        return value
    if kind == "address":
        return _address(value) if isinstance(value, dict) else mask("text", str(value))
    v = value if isinstance(value, str) else str(value)
    if kind == "free_text":
        return _free_text(v)
    if MASKED[kind].fullmatch(v):
        return v
    return {"phone": _phone, "email": _email, "text": _text}[kind](v)


def _get(data: Any, path: str) -> Any:
    head, _, key = path.partition(".")
    top = data.get(head) if isinstance(data, Mapping) else getattr(data, head, None)
    if not key:
        return top
    return top.get(key) if isinstance(top, Mapping) else None


def _mask_deep(value: Any, key: str, kind: str) -> Any:
    if isinstance(value, dict):
        return {k: mask(kind, v) if k == key and not isinstance(v, (dict, list)) else _mask_deep(v, key, kind)
                for k, v in value.items()}
    return [_mask_deep(v, key, kind) for v in value] if isinstance(value, list) else value


def mask_paths(data: dict[str, Any], paths: Mapping[str, str]) -> dict[str, Any]:
    """A copy of `data` (a row as JSON, or an audit side) with each path present masked."""
    if not paths or not isinstance(data, dict):
        return data
    out = dict(data)
    for path, kind in paths.items():
        head, _, key = path.partition(".")
        if head not in out:
            continue
        if not key:
            out[head] = mask(kind, out[head])
        elif key.startswith("**."):
            out[head] = _mask_deep(out[head], key[3:], kind)
        elif isinstance(out[head], dict) and key in out[head]:
            out[head] = {**out[head], key: mask(kind, out[head][key])}
    return out


def mask_change(table: str, side: dict[str, Any] | None) -> dict[str, Any] | None:
    """An audit row's before / after of `table`, its model's sensitive paths masked."""
    return mask_paths(side, sensitive_of(_BY_TABLE.get(table))) if side else side


# service name -> the model its request bodies follow (platform/services.py registers every service): the audit log's
# action parameters are masked by it, when written and when read (old rows too).
_BY_SERVICE: dict[str, Callable[[], type | None]] = {}
HIDDEN = BULLET * 3


def register_parameters(service_name: str, model: Callable[[], type | None]) -> None:
    _BY_SERVICE[service_name] = model


def mask_parameters(service_name: str | None, parameters: Any) -> Any:
    """An action's parameters (its request body) with its service's model's sensitive paths masked, and its
    `__hidden_parameters__` (top-level keys a person may mistype a secret into: kept whole on the record, never in the
    audit log) replaced by HIDDEN; the rest whole."""
    get = _BY_SERVICE.get(service_name or "")
    model = get() if get else None
    if not isinstance(parameters, dict) or model is None:
        return parameters
    out = mask_paths(parameters, sensitive_of(model))
    hidden = [k for k in getattr(model, "__hidden_parameters__", ()) if k in out and out[k] not in (None, "")]
    return {**out, **{k: HIDDEN for k in hidden}} if hidden else out


class MaskedRead(BaseModel):
    """A read schema of a model with sensitive paths: every answer (JSON) carries them masked. And of a model with
    field access (field_access.py, P1.4): every answer leaves out the fields hidden from the person, by the plan the
    service attached to the row (none attached: every declared field left out — fail closed)."""
    masks: ClassVar[type | None] = None
    _field_plan: dict[str, str] | None = PrivateAttr(default=None)

    @model_serializer(mode="wrap")
    def _masked(self, handler: SerializerFunctionWrapHandler, info: SerializationInfo) -> Any:
        data = handler(self)
        if info.mode_is_json() and type(self).masks is not None:
            from uniops_base.field_access import drop_hidden
            data = drop_hidden(mask_paths(data, sensitive_of(type(self).masks)), type(self).masks, self._field_plan)
        return data


def reveal_value(entity: Any, path: str) -> Any:
    """The real value at `path` of a row (the ORM row: never masked)."""
    return copy.deepcopy(_get(entity, path))


def meta_of(model: type | None) -> list[dict[str, str]]:
    return [{"path": p, "kind": k} for p, k in sensitive_of(model).items() if "**" not in p]


# ── writes ───────────────────────────────────────────────────────────────────
def _address_kind(key: str) -> str:
    return "zip" if key == "zip" else "phone" if key == "phone" else "text"


def _looks_masked(kind: str, value: str) -> bool:
    """Whether `value` has the very shape a mask of `kind` has (a write that brings one back is checked)."""
    pattern = MASKED.get(kind)
    return bool(pattern and pattern.fullmatch(value))


def _restore_one(kind: str, path: str, incoming: Any, stored: Any) -> Any:
    if kind == "address" and isinstance(incoming, dict):
        stored_d = stored if isinstance(stored, dict) else {}
        out = dict(incoming)
        for k, x in incoming.items():
            if isinstance(x, str) and BULLET in x and x != stored_d.get(k):
                if isinstance(stored_d.get(k), str) and mask("address", {k: stored_d[k]})[k] == x:
                    out[k] = stored_d[k]
                elif not _looks_masked(_address_kind(k), x):
                    continue  # a bullet typed in (a list, a name): taken as written
                else:
                    raise InvalidInput("sensitive.masked_value", f"{path}.{k} is masked: type it again, or leave it as it was",
                                       {"field": f"{path}.{k}"})
        return out
    if not isinstance(incoming, str) or BULLET not in incoming or incoming == stored:
        return incoming
    if kind == "free_text":
        # Each masked piece of the stored text, given back where the incoming text kept it as it was; then any mask
        # still in it (one the stored text did not have there) is refused. Other bullets (a list) are text.
        out = incoming
        if isinstance(stored, str):
            pieces = [m.group(0) for m in EMAIL.finditer(stored)] + [stored[a:b] for a, b in _phone_spans(stored)]
            for piece in pieces:
                masked = mask("free_text", piece)
                if masked != piece and masked in out:
                    out = out.replace(masked, piece, 1)
        if not any(m.group(0) not in (stored or "") for m in MASK_IN_TEXT.finditer(out)):
            return out
    elif isinstance(stored, str) and mask(kind, stored) == incoming:
        return stored
    elif not _looks_masked(kind, incoming):
        return incoming  # a bullet typed in, not a mask's shape: taken as written
    raise InvalidInput("sensitive.masked_value", f"{path} is masked: type it again, or leave it as it was", {"field": path})


def restore(model: type, values: dict[str, Any], stored: Any = None) -> dict[str, Any]:
    """`values` (column -> value, as a write received them) with every sensitive path that came back masked given its
    stored value (`stored`: the row being changed; None for a new one). A masked value that is not the stored one's
    mask: 422 sensitive.masked_value."""
    out = dict(values)
    for path, kind in sensitive_of(model).items():
        head, _, key = path.partition(".")
        if head not in out or out[head] is None:
            continue
        if not key:
            out[head] = _restore_one(kind, path, out[head], _get(stored, path) if stored is not None else None)
        elif isinstance(out[head], dict) and key in out[head]:
            out[head] = {**out[head], key: _restore_one(kind, path, out[head][key],
                                                       _get(stored, path) if stored is not None else None)}
    return out
