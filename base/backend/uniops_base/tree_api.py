"""A tree's API (design F5.1 / step 3 P2): browse it level by level, find a node by name with its path, label nodes by
id, and change its shape — add, move, rename, archive — under the tree's rules. One service per tree, declared by the
module; one router for it (`tree_router`).

    class ShopRegions(TreeService):
        model = Region                       # a Hierarchical record type
        read_permission, write_permission = "shop.read", "shop.config"
        under = {"country": {None}, "region": {"country"}}   # which kinds a node of each kind may sit under

A node's kind, name, code, match_key, auto_created and active are used where the model has them. `match_key_for`
gives the key a node is matched by (unique under one parent with its kind: a duplicate is 409 tree.duplicate).
Reads need the read permission, changes the write one; every change is an ORM write (audited, versioned).
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any, ClassVar

from fastapi import Depends, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from uniops_base.commands import check_version
from uniops_base.data_filter import integrity
from uniops_base.errors import BusinessError, InvalidInput, NotFound
from uniops_base.routes import Router
from uniops_base.services import Service
from uniops_base.tree import add, check_can_archive, lock_tree, move

MAX_Q = 100
MAX_IDS = 200


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]  # never only spaces


class NodeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    parent_id: int | None = None
    kind: str = Field(max_length=40)
    name: Name | None = None  # may come from what it names (`ref`, e.g. a partner's name)
    code: str | None = Field(default=None, max_length=40)  # the tree's own column may be shorter (checked: 422)
    # What a node of some kinds is the node OF (a partner's code, a location's GLN): its identity (TreeService.refs).
    ref: str | None = Field(default=None, max_length=60)


class NodePatch(BaseModel):
    """Only what is sent changes: `code` sent as null or "" clears it; left out, it stays."""
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    code: str | None = Field(default=None, max_length=40)


class MoveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    parent_id: int | None = None


class TreeService(Service):
    model: ClassVar[type]
    read_permission: ClassVar[str]
    write_permission: ClassVar[str]
    under: ClassVar[Mapping[str, set[str | None] | frozenset[str | None]]] = {}
    kind_order: ClassVar[tuple[str, ...]] = ()  # how siblings of several kinds are ordered (then by name)
    # Kinds whose node is named by a code (a province: ON): the code is required, one of these (None: any), and fixed
    # once given — it is the node's match key, what other code finds it by.
    coded: ClassVar[Mapping[str, frozenset[str] | None]] = {}
    # Kinds a person never adds (seeded, with fixed keys): 422 tree.kind_reserved.
    reserved: ClassVar[frozenset[str]] = frozenset()
    # Kinds that are the node OF something (`NodeIn.ref`): kind → what it is called ("Partner", "GLN").
    refs: ClassVar[Mapping[str, str]] = {}

    async def _ref_options(self, kind: str) -> list[dict[str, str]] | None:  # noqa: ARG002
        """What `ref` may be for a kind, as choices ({value, label}); None: typed freely."""
        return None

    async def _identity(self, kind: str, name: str | None, code: str | None, ref: str | None, parent: Any | None = None
                        ) -> dict[str, Any]:
        """The fields that say which node this is — at least `match_key` (where the model has one), and the name when
        it comes from what the node is of. The module's rule per kind: a node a person adds must be the one other code
        (the orders' filing) would find, never a twin of it."""
        if name is None:
            raise BusinessError("tree.name_required", "A name is required", {"kind": kind}, status_code=422)
        return {"match_key": self.match_key_for(kind, name, code)} if hasattr(self.model, "match_key") else {}

    def match_key_for(self, kind: str, name: str, code: str | None) -> str:  # noqa: ARG002
        """The key a node is found by — set once, when it is made (a rename never changes it: other code holds it)."""
        return " ".join(name.casefold().split())

    def _code(self, kind: str, code: str | None) -> str | None:
        code = (code or "").strip() or None
        column = getattr(self.model.__table__.c, "code", None)
        limit = getattr(getattr(column, "type", None), "length", None)
        if code is not None and limit is not None and len(code) > limit:
            raise BusinessError("tree.code_too_long", f"A code is at most {limit} characters", {"max": limit}, status_code=422)
        if kind in self.coded:
            allowed = self.coded[kind]
            if code is None:
                raise BusinessError("tree.code_required", f"A {kind} needs its code", {"kind": kind,
                                    "allowed": sorted(allowed) if allowed else None}, status_code=422)
            code = code.upper()
            if allowed is not None and code not in allowed:
                raise BusinessError("tree.code_unknown", f"{code} is not a {kind} code", {"kind": kind, "allowed": sorted(allowed)},
                                    status_code=422)
        return code

    # ── reading ────────────────────────────────────────────────────────────
    def _node(self, n: Any, children: int = 0) -> dict[str, Any]:
        m = self.model
        return {"id": n.id, "parent_id": n.parent_id, "depth": n.depth, "version": getattr(n, "version", None),
                **{k: getattr(n, k) for k in ("kind", "name", "code", "auto_created", "active") if hasattr(m, k)},
                "child_count": children}

    async def meta(self) -> dict[str, Any]:
        await self._authorize(self.read_permission)
        return {"kinds": {k: sorted(p or "" for p in v) for k, v in self.under.items()}, "kind_order": list(self.kind_order),
                "coded": {k: sorted(v) if v else None for k, v in self.coded.items()}, "reserved": sorted(self.reserved),
                "refs": {k: {"label": label, "options": await self._ref_options(k)} for k, label in self.refs.items()},
                # whether nodes are ever made automatically (to review): a tree without them offers no "To review"
                "reviewable": hasattr(self.model, "auto_created")}

    async def children(self, parent_id: int | None) -> list[dict[str, Any]]:
        """One level: the nodes under `parent_id` (None: the roots), each with how many it has under it."""
        await self._authorize(self.read_permission)
        m, kid = self.model, aliased(self.model)
        count = select(func.count()).select_from(kid).where(kid.parent_id == m.id).correlate(m).scalar_subquery()
        q = select(m, count).where(m.parent_id.is_(None) if parent_id is None else m.parent_id == parent_id)
        rows = (await self.s.execute(q)).all()
        order = {k: i for i, k in enumerate(self.kind_order)}
        rows.sort(key=lambda r: (order.get(getattr(r[0], "kind", ""), 99), str(getattr(r[0], "name", r[0].id)).casefold()))
        return [self._node(n, c) for n, c in rows]

    async def _paths(self, nodes: list[Any]) -> dict[int, list[dict[str, Any]]]:
        ids = {int(i) for n in nodes for i in n.path.strip("/").split("/") if i}
        named = {r.id: r for r in (await self.s.execute(select(self.model).where(self.model.id.in_(ids)))).scalars()} if ids else {}
        return {n.id: [{"id": int(i), "name": getattr(named.get(int(i)), "name", None)} for i in n.path.strip("/").split("/") if i]
                for n in nodes}

    async def search(self, q: str, limit: int = 30, auto_created: bool | None = None) -> list[dict[str, Any]]:
        """Nodes whose name (or match key) holds `q` ("%" and "_" are plain), with their paths; nearest the root first."""
        await self._authorize(self.read_permission)
        m = self.model
        stmt = select(m)
        text = q.strip()[:MAX_Q]
        if text:
            cond = m.name.icontains(text, autoescape=True)
            if hasattr(m, "match_key"):
                cond = cond | m.match_key.icontains(self.match_key_for("", text, None), autoescape=True)
            stmt = stmt.where(cond)
        if auto_created is not None and hasattr(m, "auto_created"):
            stmt = stmt.where(m.auto_created.is_(auto_created))
        elif auto_created:  # a tree that never makes a node by itself has none to review
            return []
        nodes = list((await self.s.execute(stmt.order_by(m.depth, m.name).limit(max(1, min(limit, 100))))).scalars())
        paths = await self._paths(nodes)
        return [{**self._node(n), "path": paths[n.id]} for n in nodes]

    async def paths(self, ids: list[int]) -> dict[int, list[dict[str, Any]]]:
        await self._authorize(self.read_permission)
        if len(ids) > MAX_IDS:
            raise InvalidInput("tree.too_many_ids", f"at most {MAX_IDS} ids", {"max": MAX_IDS})
        if any(not 0 < i < 2**31 for i in ids):
            raise InvalidInput("tree.bad_ids", "node ids are positive integers")
        nodes = list((await self.s.execute(select(self.model).where(self.model.id.in_(ids))))) if ids else []
        return await self._paths([r[0] for r in nodes])

    # ── changing its shape ─────────────────────────────────────────────────
    async def _get(self, node_id: int) -> Any:
        n = await self.s.get(self.model, node_id)
        if n is None:
            raise NotFound(self.model.__name__, node_id)
        return n

    def _check_kind(self, kind: str, parent: Any | None) -> None:
        if not self.under:
            return
        parent_kind = getattr(parent, "kind", None) if parent is not None else None
        if kind not in self.under or parent_kind not in self.under[kind]:
            allowed = sorted(p or "(top level)" for p in self.under.get(kind, ()))
            raise BusinessError("tree.kind_not_allowed", f"A {kind} cannot sit {'under a ' + parent_kind if parent_kind else 'at the top'}",
                                {"kind": kind, "parent_kind": parent_kind, "allowed": allowed}, status_code=422)

    async def _flush(self, parent_id: int | None, kind: str | None) -> None:
        try:
            await self.s.flush()
        except IntegrityError as e:
            raise self._duplicate(e, parent_id, kind) from None

    async def add(self, data: NodeIn) -> dict[str, Any]:
        await self._authorize(self.write_permission)
        parent = await self._get(data.parent_id) if data.parent_id is not None else None
        if data.kind in self.reserved:
            raise BusinessError("tree.kind_reserved", f"A {data.kind} is not added by hand", {"kind": data.kind}, status_code=422)
        self._check_kind(data.kind, parent)
        code = self._code(data.kind, data.code)
        if data.kind in self.refs and not (data.ref or "").strip():
            raise BusinessError("tree.ref_required", f"A {data.kind} needs its {self.refs[data.kind]}", {"kind": data.kind},
                                status_code=422)
        identity = await self._identity(data.kind, data.name, code, (data.ref or "").strip() or None, parent)
        name = identity.pop("name", None) or data.name
        limit = self._length("name")
        if name and limit and len(name) > limit:  # a name taken from what the node is of (a partner's): cut to fit
            name = name[:limit].rstrip()
        fields: dict[str, Any] = {"kind": data.kind, "name": name, **identity}
        if hasattr(self.model, "code"):
            fields["code"] = code
        try:
            node = await add(self.s, self.model(**fields), data.parent_id)  # flushes: a duplicate fails here
        except IntegrityError as e:
            raise self._duplicate(e, data.parent_id, data.kind) from None
        return self._node(node)

    def _length(self, column: str) -> int | None:
        """The model's column's length (a String's), to refuse (422) or cut what would not fit, never a 500."""
        col = getattr(self.model.__table__.c, column, None)
        return getattr(getattr(col, "type", None), "length", None)

    @staticmethod
    def _duplicate(e: IntegrityError, parent_id: int | None, kind: str | None) -> Exception:
        if "uq_" in str(e.orig):  # one of the tree's unique keys: (parent, kind, key), a partner's or a GLN's node
            return BusinessError("tree.duplicate", "That node is already there", {"parent_id": parent_id, "kind": kind},
                                 status_code=409)
        # Any other refusal of the database (a node it names gone meanwhile, a value it does not take): said, never a 500.
        return BusinessError("tree.invalid", "That change cannot be made as it is: look again and retry",
                             {"parent_id": parent_id, "kind": kind}, status_code=422)

    async def _check_sibling_name(self, n: Any, name: str) -> None:
        """A rename may not give a node the name of a sibling of its kind (its key never changes, so only the name
        would tell them apart): names compared as keys are (case, accents and spaces do not count), under the tree's
        lock (no sibling renamed meanwhile). Keys themselves stay unique by the database's index, on add."""
        await lock_tree(self.s, self.model)
        m = self.model
        key = self.match_key_for(getattr(n, "kind", ""), name, None)
        with integrity(self.s, "a duplicate name is one whoever may see the sibling"):
            siblings = (await self.s.execute(select(m).where(
                m.parent_id.is_(None) if n.parent_id is None else m.parent_id == n.parent_id, m.id != n.id,
                *([m.kind == n.kind] if hasattr(m, "kind") else [])))).scalars().all()
        for sib in siblings:
            if key == self.match_key_for(getattr(sib, "kind", ""), sib.name, None):
                # The sibling may be one this person may not see: nothing of it is told (its name as stored), whoever asks.
                raise BusinessError("tree.duplicate", f"A {getattr(n, 'kind', 'node')} with this name already exists here",
                                    {"parent_id": n.parent_id, "kind": getattr(n, "kind", None)}, status_code=409)

    async def update(self, node_id: int, data: NodePatch, version: int | None) -> dict[str, Any]:
        await self._authorize(self.write_permission)
        n = await self._get(node_id)
        check_version(n, version)
        kind = getattr(n, "kind", "")
        parent_id = n.parent_id  # read now: after a failed flush the row is expired
        if data.name is not None and data.name != n.name:
            await self._check_sibling_name(n, data.name)
            n.name = data.name
        if "code" in data.model_fields_set and hasattr(n, "code"):
            if kind not in self.coded:
                n.code = self._code(kind, data.code)
            elif n.code is None and (data.code or "").strip():
                # A coded node without its code (made before codes were required): given now, and keyed by it.
                n.code = self._code(kind, data.code)
                if hasattr(n, "match_key"):
                    n.match_key = self.match_key_for(kind, n.name, n.code)
            elif (data.code or "").strip().upper() != (n.code or ""):
                raise BusinessError("tree.code_fixed", f"A {kind}'s code is how it is found: it does not change. "
                                    "Archive it and add the right one", {"kind": kind}, status_code=422)
        # The match key is never changed by a rename: it is what other code (the orders' filing) finds the node by.
        await self._flush(parent_id, kind)
        return self._node(n)

    async def move(self, node_id: int, parent_id: int | None) -> dict[str, Any]:
        await self._authorize(self.write_permission)
        n = await self._get(node_id)
        parent = await self._get(parent_id) if parent_id is not None else None
        kind = getattr(n, "kind", None)  # read now: after a failed flush the row is expired and the session unusable
        self._check_kind(kind or "", parent)
        try:
            await move(self.s, self.model, node_id, parent_id)  # flushes: the same key under the new parent fails here
            await self.s.flush()
        except IntegrityError as e:
            raise self._duplicate(e, parent_id, kind) from None
        await self.s.refresh(n)
        return self._node(n)

    async def deactivate(self, node_id: int) -> dict[str, Any]:
        await self._authorize(self.write_permission)
        await lock_tree(self.s, self.model)  # no child added meanwhile under what is being archived
        n = await self._get(node_id)
        await check_can_archive(self.s, self.model, node_id)
        n.active = False
        await self.s.flush()
        return self._node(n)

    async def activate(self, node_id: int) -> dict[str, Any]:
        await self._authorize(self.write_permission)
        await lock_tree(self.s, self.model)
        n = await self._get(node_id)
        if n.parent_id is not None and not getattr(await self._get(n.parent_id), "active", True):
            raise BusinessError("tree.parent_inactive", "Activate the node above it first", {"parent_id": n.parent_id}, status_code=409)
        n.active = True
        await self.s.flush()
        return self._node(n)

    async def reviewed(self, node_id: int) -> dict[str, Any]:
        """A node a classification made has been looked at by a person: it leaves the "to review" list."""
        await self._authorize(self.write_permission)
        n = await self._get(node_id)
        if getattr(n, "auto_created", False):
            n.auto_created = False
            await self.s.flush()
        return self._node(n)


def tree_router(service: type[TreeService], *, uow: Any, prefix: str, tags: list[str] | None = None) -> Router:
    """GET rules, children, search, paths; POST add, {id}/move, {id}/deactivate, {id}/activate, {id}/reviewed; PUT {id} (name, code)."""
    dep = Depends(uow)  # a default, not an annotation: this module's annotations are strings (postponed)
    r = Router(prefix=prefix, tags=tags or ["trees"])

    @r.get("/rules")  # which kind may sit under which (not a list's /meta)
    async def meta(u: Any = dep):
        return await service(u).meta()

    @r.get("/children")
    async def children(u: Any = dep, parent: int | None = None):
        return await service(u).children(parent)

    @r.get("/search")
    async def search(u: Any = dep, q: Annotated[str, Query(max_length=MAX_Q)] = "", limit: int = 30, auto_created: bool | None = None):
        return await service(u).search(q, limit, auto_created)

    @r.get("/paths")
    async def paths(u: Any = dep, ids: Annotated[str, Query(max_length=4000)] = ""):
        try:
            wanted = [int(x) for x in ids.split(",") if x.strip()]
        except ValueError as e:
            raise InvalidInput("tree.bad_ids", "ids are node ids, comma-separated") from e
        return await service(u).paths(wanted)

    @r.post("", status_code=201)
    async def create(data: NodeIn, u: Any = dep):
        return await service(u).add(data)

    @r.put("/{id}")
    async def patch(id: int, data: NodePatch, version: int | None = None, u: Any = dep):
        return await service(u).update(id, data, version)

    @r.post("/{id}/move")
    async def move_(id: int, data: MoveIn, u: Any = dep):
        return await service(u).move(id, data.parent_id)

    @r.post("/{id}/deactivate")
    async def deactivate(id: int, u: Any = dep):
        return await service(u).deactivate(id)

    @r.post("/{id}/activate")
    async def activate(id: int, u: Any = dep):
        return await service(u).activate(id)

    @r.post("/{id}/reviewed")
    async def reviewed(id: int, u: Any = dep):
        return await service(u).reviewed(id)

    return r
