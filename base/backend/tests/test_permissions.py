"""Permission definitions (platform/permissions.py): a throwaway module's tree, each rule shown both ways."""
from __future__ import annotations

import pytest

from uniops_base.permissions import (PermissionDefinition, PermissionDefinitionContext, PermissionDefinitionProvider,
                                      PermissionDefinitions)
from uniops_base.seeds import SeedItem, seed_plan


class Shop(PermissionDefinitionProvider):
    def define(self, ctx):
        g = ctx.group("shop", "Shop")
        read = g.add("shop.read", "View Shop", sort=1)
        operate = read.child("shop.order.operate", "Operate", sort=2)
        operate.child("shop.order.refund", "Refund", sort=3)
        g.add("shop.preview", "Preview", requires_feature="SHOP_PREVIEW")
        g.add("shop.portal", "Partner portal", external=True)


DEFS = PermissionDefinitions([Shop()])


def asker(held: set[str]):
    async def granted(key: str) -> bool:
        return key in held
    return granted


def on(*features: str):
    return lambda name: name in features


async def test_a_child_counts_with_its_parent_and_not_without():
    assert await DEFS.is_granted("shop.order.operate", granted=asker({"shop.read", "shop.order.operate"}), feature_on=on())
    assert not await DEFS.is_granted("shop.order.operate", granted=asker({"shop.order.operate"}), feature_on=on())
    # all the way up: a grandchild needs its parent and the root
    assert await DEFS.is_granted("shop.order.refund", granted=asker({"shop.read", "shop.order.operate", "shop.order.refund"}),
                                 feature_on=on())
    assert not await DEFS.is_granted("shop.order.refund", granted=asker({"shop.read", "shop.order.refund"}), feature_on=on())


async def test_a_key_needing_a_feature_counts_only_while_it_is_on():
    held = asker({"shop.preview"})
    assert await DEFS.is_granted("shop.preview", granted=held, feature_on=on("SHOP_PREVIEW"))
    assert not await DEFS.is_granted("shop.preview", granted=held, feature_on=on())


async def test_an_external_principal_holds_only_keys_marked_external():
    held = asker({"shop.read", "shop.portal"})
    assert await DEFS.is_granted("shop.portal", granted=held, feature_on=on(), external=True)
    assert not await DEFS.is_granted("shop.read", granted=held, feature_on=on(), external=True)  # granted, but internal
    assert await DEFS.is_granted("shop.read", granted=held, feature_on=on())  # the same grant, an internal principal


async def test_an_unknown_key_is_denied_even_if_granted():
    assert not await DEFS.is_granted("shop.nope", granted=asker({"shop.nope"}), feature_on=on())


class Narrow(PermissionDefinitionProvider):  # Sales 2b35d7b9e, with the base's zones
    def define(self, ctx):
        g = ctx.group("shop", "Shop")
        read = g.add("shop.read", "View Shop", sort=1)
        read.child("shop.order.operate", "Operate", sort=2)
        read.child("shop.order.create", "Create", sort=3, included_in=("shop.order.operate",))
        g.add("shop.beta", "Beta", requires_feature="BETA")
        read.child("shop.order.draft", "Draft", sort=4, included_in=("shop.beta",))
        g.add("shop.office", "Office", zones=("intranet",))
        read.child("shop.order.note", "Note", sort=5, included_in=("shop.office",))
        g.add("shop.partner", "Partner work", external=True)
        read.child("shop.order.look", "Look", external=True, included_in=("shop.partner",))


NARROW = PermissionDefinitions([Narrow()])


async def test_a_key_included_in_a_broader_one_counts_for_whom_holds_either_and_only_as_that_key_counts():
    create = "shop.order.create"
    assert await NARROW.is_granted(create, granted=asker({"shop.read", create}), feature_on=on())  # its own grant
    assert await NARROW.is_granted(create, granted=asker({"shop.read", "shop.order.operate"}), feature_on=on())  # broad
    assert not await NARROW.is_granted("shop.order.operate", granted=asker({"shop.read", create}),
                                       feature_on=on())  # not back
    assert not await NARROW.is_granted(create, granted=asker({"shop.read"}), feature_on=on())  # neither
    assert not await NARROW.is_granted(create, granted=asker({"shop.order.operate", create}),
                                       feature_on=on())  # no parent
    # the broader key counts as itself: its feature off, it includes nothing
    assert not await NARROW.is_granted("shop.order.draft", granted=asker({"shop.read", "shop.beta"}), feature_on=on())
    assert await NARROW.is_granted("shop.order.draft", granted=asker({"shop.read", "shop.beta"}), feature_on=on("BETA"))


async def test_the_broader_key_counts_only_from_its_zones_and_for_an_external_principal_only_if_external():
    note, held = "shop.order.note", asker({"shop.read", "shop.office"})
    assert await NARROW.is_granted(note, granted=held, feature_on=on(), zones=frozenset({"intranet"}))  # admit
    assert not await NARROW.is_granted(note, granted=held, feature_on=on(), zones=frozenset({"internet"}))  # deny
    assert not await NARROW.is_granted(note, granted=held, feature_on=on())  # deny: no zone at all
    look = "shop.order.look"
    assert not await NARROW.is_granted(look, granted=asker({"shop.read", "shop.partner"}), feature_on=on(),
                                       external=True)  # deny: its parent shop.read is not external
    assert await NARROW.is_granted(look, granted=asker({"shop.read", "shop.partner"}), feature_on=on())  # admit


def test_an_included_in_that_cannot_hold_is_refused_when_it_loads():
    def tree(**kw):
        class T(PermissionDefinitionProvider):
            def define(self, ctx):
                g = ctx.group("shop", "Shop")
                read = g.add("shop.read", "View Shop")
                read.child("shop.order.operate", "Operate", **kw.get("operate", {}))
                read.child("shop.order.create", "Create", included_in=kw["into"])
                ctx.group("other", "Other").add("other.x", "X")
        return PermissionDefinitions([T()])
    assert tree(into=("shop.order.operate",)).keys()  # sound
    for into, words in ((("shop.ghost",), "not a permission"), (("shop.read",), "its own key or parent"),
                        (("shop.order.create",), "its own key or parent"), (("other.x",), "in another group")):
        with pytest.raises(ValueError, match=words):
            tree(into=into)
    with pytest.raises(ValueError, match="one level only"):
        tree(into=("shop.order.operate",), operate={"included_in": ("other.x",)})


class Orphan(PermissionDefinitionProvider):
    def define(self, ctx):
        ctx.group("shop", "Shop")
        ctx._add("shop", "shop.child", "Child", parent="shop.ghost")


def test_a_broken_tree_is_refused_when_it_loads_and_a_sound_one_is_not():
    with pytest.raises(ValueError, match="parent 'shop.ghost' is not a permission"):
        PermissionDefinitions([Orphan()])
    assert PermissionDefinitions([Shop()], known_features={"SHOP_PREVIEW"}).keys() == DEFS.keys()
    with pytest.raises(ValueError, match="feature 'SHOP_PREVIEW' does not exist"):
        PermissionDefinitions([Shop()], known_features=set())


async def test_a_broken_chain_at_run_time_denies_never_grants_on_the_child_alone():
    broken = PermissionDefinitions([])
    broken._defs.update({"a.x": PermissionDefinition("a.x", "X", "a", parent="a.ghost"),
                         "a.p": PermissionDefinition("a.p", "P", "a", parent="a.q"),
                         "a.q": PermissionDefinition("a.q", "Q", "a", parent="a.p")})
    held = asker({"a.x", "a.ghost", "a.p", "a.q"})
    assert not await broken.is_granted("a.x", granted=held, feature_on=on())   # parent unknown
    assert not await broken.is_granted("a.p", granted=held, feature_on=on())   # a cycle
    assert await DEFS.is_granted("shop.read", granted=asker({"shop.read"}), feature_on=on())  # a sound one does


def test_a_sound_tree_validates_and_broken_ones_are_named():
    assert DEFS.validate(known_features={"SHOP_PREVIEW"}) == []
    assert DEFS.validate() == ["shop.preview: feature 'SHOP_PREVIEW' does not exist"]
    broken = PermissionDefinitions([])
    broken._defs.update({
        "a.x": PermissionDefinition("a.x", "X", "a", parent="a.ghost"),
        "a.p": PermissionDefinition("a.p", "P", "a", parent="a.q"),
        "a.q": PermissionDefinition("a.q", "Q", "a", parent="a.p"),
        "a.c": PermissionDefinition("a.c", "C", "b", parent="a.q"),
    })
    problems = broken.validate()
    assert "a.x: parent 'a.ghost' is not a permission" in problems
    assert "permission 'a.p': its parent chain is a cycle" in problems
    assert "a.c: its parent 'a.q' is in another group" in problems


def test_a_key_or_group_declared_twice_is_refused():
    ctx = PermissionDefinitionContext()
    g = ctx.group("shop", "Shop")
    g.add("shop.read", "View")
    with pytest.raises(ValueError, match="'shop.read' is declared twice"):
        g.add("shop.read", "Again")
    with pytest.raises(ValueError, match="group 'shop' is declared twice"):
        ctx.group("shop", "Shop")


def test_a_seed_plan_keeps_order_and_refuses_one_item_twice():
    class A:
        name = "a"
        def contribute(self):
            return [SeedItem("permission", "shop.read"), SeedItem("setting", "x")]

    class B:
        name = "b"
        def contribute(self):
            return [SeedItem("permission", "shop.read")]

    assert [(i.kind, i.key) for i in seed_plan([A()])] == [("permission", "shop.read"), ("setting", "x")]
    with pytest.raises(ValueError, match="comes from a and b"):
        seed_plan([A(), B()])
