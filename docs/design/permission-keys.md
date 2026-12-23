# Permission keys: a delete key per record type, and "a new action = a new key"

Status: DRAFT for review (2026-12-23). Nothing here is built yet.

Why: the user wants roles that are built on screens from permission keys, with more keys added as new actions
come, instead of the fixed roles Sales has today. The base already has the keys in code
(`uniops_base/permissions.py`), roles as data, and a role screen built from the code
(`identity/role_access.py`). Two things are missing:
- Edit and Delete cannot be told apart, because both use the type's `write` key.
- There is no written rule for when an action gets its own key, and how roles that already exist get it.

## 1. Today

- A record type declares `read` and `write` (`Record(..., read=, write=)`). Create, Edit and Delete all need
  `write`:
  - `CrudService` create, update, deactivate and delete call `_authorize(self.write_permission)`.
  - `data_rules.action_key` maps both "write" and "delete" to `rt.write`.
  - The role matrix ticks Create, Edit and Delete as one shared key (`role_access.py:100`, `shared_with`).
- Delete already has its own rows in data rules (`ACTION_OF["delete"] = "delete"`). Its scope is shown as
  "Same as View" until P1.2 slice 2.
- A key no module declares is denied. Since `e90502654`, a record action or a transition that names one stops
  the app at start.
- A new key reaches people only through a grant:
  - a tick on the role screen;
  - a new role's seed (`identity/seed.ensure_role` never changes a role that exists);
  - a migration that adds grant rows;
  - `included_in`.

## 2. A delete key per record type

**Declaring it.** `Record(..., delete=KEY)` is optional. `None`, the default, keeps today's behaviour, where
deleting needs `write`.
- When it is set, the key is a **child of the write key**, so it counts only together with write. It is
  **not** `included_in` write, because that would make it impossible to take Delete away from an editor, and
  taking it away is the whole point.
- `validate_record_types` checks that the key is declared and that its parent is the type's write key.

**Where it is checked.** Every removal needs the type's delete key (else write):
- `CrudService.deactivate` and `delete`;
- archive-style transitions, which keep their own key;
- `data_rules.action_key(rt, "delete")`;
- the `allowed()` answer for the "remove" verb, whose words become "Your role lets you change {many}, not
  remove them.";
- the role matrix's Delete column, which becomes its own key, no longer shared with Edit.

Create stays on `write`. A separate create key is possible the same way, but is not proposed until someone
needs it.

**Upgrade: nobody loses anything.** When an application gives a type a delete key, the same release ships a
migration that copies the write grants to the new key:
- every **live** `RolePermission` and `UserPermission` row holding the write key gets the delete key too, retired
  roles included. A grant that skips retired roles silently takes rights away from whoever gets that role back
  later; we have hit that before.
- A base helper does the copy for any key split: `copy_grants(op, from_key=..., to_key=..., reason=...)`.
  - It writes `created_by_name = "migration: <reason>"`, so the role's History says where the grant came from.
- After the upgrade, an administrator takes Delete away from the roles that should not have it, on the screen.
- Units hold roles, not keys, so they need nothing.

**Tests (when built), each deny next to its admit:**
- an editor without the delete key cannot deactivate or delete, but can edit;
- with the key, they can;
- the matrix shows Delete as its own key;
- `copy_grants` copies live rows only, retired roles included, and twice gives the same result;
- start-up refuses a delete key that is undeclared or has the wrong parent.

## 3. The rule: a new action and its key

1. **An action that is a kind of edit uses the type's write key.** For example "Set city" or "Set owner", where
   the record's fields change the way the edit form would change them. No new key.
2. **Anything a person may reasonably be refused on its own gets its own key.** Examples: archive, settle,
   reveal, send to a partner, retry a file. The key is declared in the module's provider as a child of the key
   it needs together with (read or write), with a label in plain words.
3. **How the roles that already exist get the new key: decide one of three when the key is added, and say it in
   the commit:**

   | Case | What it is | How holders get it |
   |---|---|---|
   | a. New power | Nobody could do this before (a new feature) | Nobody gets it automatically. An administrator ticks it on the role screen; the release note names it. A new role's seed may include it. |
   | b. Split | Part of a key people already hold becomes its own key (delete out of write) | A `copy_grants` migration in the same release, so nobody loses anything on upgrade. |
   | c. Narrow part of a broad key | A key for part of a broader key's work (`order.create` inside `order.operate`), so a smaller role can have only that part | `included_in=(broad,)`. No migration; holders of the broad key have it at once. It cannot be taken away from them, by design. |

4. **Never write "this key or that key" in code.** Use `included_in`. Never grant to existing roles from a seed.
5. **Every new key comes with a deny test next to its admit test.** The action refuses a person without the key
   and admits a person with it. The start-up check (`e90502654`) catches a key nobody declared.

## 4. Upgrading an install that already exists

This happened when 9e6d5aaf0 was deployed on :5198 (2026-12-23):
- The seed only creates. `ensure_user` left Dan's roles as they were, so the new `files_clerk` role never reached
  him; it was granted by hand, through `POST /identity/users/{id}/roles`, which is audited.
- `ensure_role` did not add the connections or files keys to the existing admin role.
- `seed_connections` left the live Partner at `after_read=leave`.

A seed is create-only on purpose: what an administrator changed on a screen must survive every start. So the
rule is that **an upgrade never changes existing roles, people or seeded rows by itself, with one exception
(case b)**. Instead, the gap is shown where the administrator works, so a release never depends on someone
reading a note.

| What is new | On an existing install | Where the administrator learns it |
|---|---|---|
| A new key (case a) | Nobody holds it | Roles screen: a "New permissions nobody holds yet" band at the top (keys declared with no live grant, worked out from the code and the grants, not stored), each with "Give to a role…". Health: one warning line with the count, linking to the band. |
| A key split (case b) | A `copy_grants` migration in the same release: the only automatic change, because without it people would lose a right they had | The role's History ("migration: <reason>") |
| A key the seed now gives an existing role (the admin role and the connections or files keys) | Not added | Roles screen, on that role: "The starting set also has: …", with "Add these" (one audited change with a reason) or "Not for this role", which is remembered, so it stops asking. The seed's lists are already in code, so this is worked out, not stored. |
| A new role in the seed | Created at the next start (`ensure_role` creates what is missing) | Nothing to do |
| A new role for existing people (Dan → `files_clerk`) | **Never automatic.** Who gets a role is a decision about people, not code. | The same Roles band, for a new seeded role with no holders: "New role, nobody has it yet", with its Members tab open |
| A new setting, or a changed default, on a seeded row (the Partner's `after_read`) | The row is not touched | Health: "This setting differs from the starting value" per row, with "Use the new value" (audited). A release that must change it for everyone (a correction, not a preference) ships a migration that says so in the commit. |

So nothing changes on its own except a key split, and everything else appears once on the screen of whoever can
decide it. These read-only checks (keys without holders, the seed's keys a role lacks, seeded rows that differ)
can be built and tested before the delete key itself.

## 5. Open questions for review

- Should `copy_grants` also write one audit row per copied grant? A migration runs outside a unit of work, so
  today it would leave only `created_by_name`.
- Should a type with a delete key also split Create? I suggest not until it is needed.
- The order: the delete key first (it also closes "Same as View" for Delete in P1.2 slice 2), or together with
  that slice.
