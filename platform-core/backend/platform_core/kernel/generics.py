"""bound_args (M1 §2.2): which type arguments a class binds for a generic base."""

from __future__ import annotations

from typing import Any, TypeVar, get_args, get_origin


def bound_args(cls: type, target: type) -> tuple[Any, ...]:
    """Type arguments ``cls`` binds for generic ``target``, walking ``__orig_bases__`` and substituting TypeVars
    through intermediate generics. A still-free TypeVar is returned as the TypeVar. TypeError if cls ∌ target."""
    if not (isinstance(cls, type) and issubclass(cls, target)):
        raise TypeError(f"{cls!r} does not derive from {target.__name__}")

    def walk(klass: type, subst: dict[Any, Any]) -> tuple[Any, ...] | None:
        for base in getattr(klass, "__orig_bases__", ()):
            origin = get_origin(base) or base
            args = tuple(subst.get(a, a) if isinstance(a, TypeVar) else a for a in get_args(base))
            if origin is target:
                return args
            if isinstance(origin, type) and issubclass(origin, target):
                found = walk(origin, dict(zip(getattr(origin, "__parameters__", ()), args)))
                if found is not None:
                    return found
        for base in klass.__bases__:  # plain (non-generic) bases
            if base is not target and isinstance(base, type) and issubclass(base, target) \
                    and base not in [get_origin(b) for b in getattr(klass, "__orig_bases__", ())]:
                found = walk(base, {})
                if found is not None:
                    return found
        return None

    found = walk(cls, {})
    if found is None:
        return tuple(getattr(target, "__parameters__", ()))  # target itself or an unbound subclass
    return found
