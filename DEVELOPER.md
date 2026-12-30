# Developer guide

This covers the architecture and the reasoning behind it — read this before
changing how gating works, not just what it looks like.

## The constraint that shaped everything

The brief this plugin was built against: gate changes to *any* NetBox object —
core models and other plugins' models alike — without maintaining a per-model
list, without depending on another plugin (notably not `netbox-branching`,
whose schema-per-branch approach is far heavier than "queue this edit"), and
without forking NetBox. The gate itself uses only **documented NetBox plugin
extension points**. Bulk actions and the marks in lists need more than those
offer; see "Patched NetBox internals".

Three NetBox facts made this possible, first confirmed against NetBox 4.2
source and since re-checked against NetBox 4.7, the only version the plugin
is tested on and the minimum it supports
(not just docs — see the comments in the modules below for exactly where):

1. **`CustomValidator`** (`extras/validators.py`) runs inside
   `NetBoxModel.clean()` (from NetBox's `post_clean` signal), *before* a
   create/update is saved, and receives the current request. Raising `ValidationError` there is caught natively by Django's
   `ModelForm` — it just shows up as a normal form error. No view overriding
   needed.
2. **`netbox.context.current_request`** is a `ContextVar` NetBox itself
   populates for the lifetime of a request (it's how NetBox attributes
   change-log entries and webhook payloads to a user). It's readable from
   anywhere, including a plain Django signal receiver — which is what makes
   gating deletes possible without a request object being threaded through.
3. **`PluginConfig.middleware`** is a normal Django middleware hook. Nothing
   plugin-specific about `process_view`/`process_exception` once registered
   this way.

Given those three, "gate everything, no model list" becomes: discover every
`NetBoxModel` subclass at startup (in NetBox's own apps also `ChangeLoggedModel`
and `AdminModel`, and users, groups and permissions; see `discovery._covers()`), run our validator from `post_clean` for all
of them, and connect one `pre_delete` receiver to all of them.

## Module map

| Module | Responsibility |
|---|---|
| `discovery.py` | The *only* place that decides "is this model gated". Everything else (validators, delete signal, the detail-page banner) sources its model list from here. |
| `accounts.py` | What users, groups and permissions need beyond other objects: they send no `post_clean`, so our validator runs after their `full_clean()`; passwords are hashed before they reach a request; `last_login` and a person's own password are let through. |
| `form_values.py` | Shows the validator many-to-many values of NetBox's plain Django forms, and skips the gate while a form has errors. |
| `holding.py` | Keeps new users, groups, permissions, event rules, ... without effect until approval; `release()` runs in `ChangeRequest.apply()`. |
| `ports.py` | The port mappings of front and rear ports, as part of the port's diff. |
| `matching.py` | `rule_matches(rule, instance)` — the constraint-matching engine behind `ApprovalRule`. Reuses `utilities.permissions.qs_filter_from_constraints`, the same helper NetBox's own `ObjectPermission` constraint evaluation uses, so the JSON filter-dict format is identical to what operators already know from the Permissions UI. |
| `models.py` | `BaseMatchRule` (abstract), `ApprovalRule`, `ChangeRequest`, `ChangeRequestApproval`, `ChangeRequestComment`, plus the plain Django models `ApproverAbsence`, `WorkTask`, `ChangeSet` and `PluginSetting` (not change-logged, never gated). The rule and request models are `NetBoxModel` subclasses — which is also how `ChangeRequest` gets change-logging and Event Rule support "for free" (see "Notifications" below). |
| `serialization.py` | Generic field-level snapshot/diff/apply. Deliberately *not* DRF-serializer-based — see "Why field-level, not DRF serializers" below. |
| `context.py` | Two `ContextVar`s: `applying_change` (the escape hatch so an *approved* write isn't gated again) and `current_batch` (groups one bulk action's `ChangeRequest` rows under one `batch_id`). |
| `gating.py` | `gate(instance, action, request)` — the single decision function both the validator and the delete signal call. Locking, bypass, auto-approval, routing all live here exactly once. |
| `validators.py` | `ApprovalGateValidator`, a `CustomValidator` subclass — the create/update entry point. |
| `signals.py` | `pre_delete` receiver — the delete entry point. Connected once per gated model at `ready()` time. |
| `middleware.py` | Opens `current_batch` around bulk edit/import/delete requests (detected by resolving the URL ourselves, since `resolver_match` isn't populated yet this early); catches `ChangeApprovalRequired` to turn an aborted delete into a redirect + message instead of a 500. |
| `permissions.py` | The bypass check — builds the exact permission string NetBox's own `ObjectPermissionBackend` expects (`<app_label>.bypass_approval_<model>`) and calls `user.has_perm()`. No new permission infrastructure. |
| `views/` (one module per page), `diff_display.py`, `forms.py`, `tables.py`, `filtersets.py`, `urls.py`, `navigation.py`, `template_content.py` | Standard NetBox UI scaffolding (`@register_model_view` + `get_model_urls()`), one `PluginTemplateExtension.alerts()` banner shared across every gated model. |
| `widgets.py` | `ApprovalsWidget`, a custom `extras.dashboard.widgets.DashboardWidget` — see "The dashboard widget" below for two real gotchas hit building it. |
| `table_styling.py` | Monkeypatches `NetBoxTable.configure()` to highlight any row with a pending `ChangeRequest`, across every model's list view generically — see its own module docstring. |
| `rack_styling.py` | Monkeypatches `dcim.svg.racks.RackElevationSVG` to draw the same pending-highlight around devices in a rack elevation. A separate patch target from `table_styling.py` because the elevation is a standalone SVG document embedded via `<object>`, not part of the host page's DOM — see its own module docstring. |
| `theme_colors.py` | Reads NetBox's own `--tblr-*` colors from its stylesheet for the rack elevation, which can't see the page's variables. No color is written in the plugin itself. |
| `pending_marks.py` | How pending objects are marked in object lists and rack elevations (the `pending_row_style` setting). |
| `inbox.py` | The Approval Inbox: your requests and what is waiting on you, grouped into sections, with the navbar count. The inbox and the dashboard widget share the compact one-line row layout and quick view. |
| `approvals.py` | Rules needing more than one approver, and copying a rule's expiry onto a request. |
| `expiry.py` | Expiring undecided requests (hourly job and `expire_change_requests` command). |
| `amend.py` | The submitter editing their own pending request ("Update request"). |
| `revision.py` | Send back for revision and resubmitting. |
| `bulk.py`, `backstop.py` | Bulk edit/import/delete as one request per object, and gating updates that skip `full_clean()`. |
| `components.py` | Components of a pending new device (and new cables with an end on it) belong to its request. `ChangeLogLabelMiddleware` labels the change log entries of such saves "Part of change request #N, waiting for approval". |
| `placement.py` | The site/rack line on the request page, and `rack_previews()`: the rack elevation(s) shown for a device request that racks, unracks or moves a device. |
| `changesets.py` | Change sets: a user's active set gives their gated changes its `batch_id`, so they are decided together like a bulk action. Drafts are hidden from approvers (`draft_batch_ids()`). |
| `absence.py` | Backup approvers: an active `ApproverAbsence` lets the stand-in decide, list and be notified for the away approver's groups. |
| `worksheet.py` | Field work: `describe()` turns a request into physical tasks (`WorkTask`), written while the request waits and rewritten on update; the inbox section, printable work sheet and rack/site panel. |
| `plugin_settings.py`, `settings_page.py` | Settings superusers change in NetBox, layered over `configuration.py`; see "Plugin settings" below. |
| `notifications.py` | NetBox in-app notifications for requests. |
| `branching.py` | Working alongside netbox-branching, if installed. |
| `rule_access.py` | Only superusers may change approval rules. |

## Patched NetBox internals

These aren't part of NetBox's plugin interface and can change in any release.
Check each one when testing a new NetBox version.

| NetBox internal | Patched in | Why | If it is gone |
|---|---|---|---|
| `BulkEditView._update_objects` | `bulk.py` | Queue each object of a bulk edit on its own | Logs an error; a bulk edit needing approval is refused by the validator |
| `BulkEditView.pre_save_operations` | `bulk.py` | See bulk edit's "Add ..." and "Remove ..." fields before the save | Logs an error; **those fields are no longer checked** |
| `BulkImportView._save_object` | `bulk.py` | Queue updates made by an import | Logs an error; the validator refuses the import |
| `save()` and `delete()` of gated models | `backstop.py`, `bulk.py` | Tell an object's own save or delete from the ones it causes | Public Django methods |
| Django's `ModelForm._post_clean` | `form_values.py` | See many-to-many values, passwords and rear ports before the save | Public behavior is unchanged, but **changes to only those values are no longer checked** |
| `full_clean()` of users, groups and permissions | `accounts.py` | Validate models that send no `post_clean` | Public Django method |
| `dcim.utils.reconcile_port_mappings` (called) | `ports.py` | Apply an approved change of rear ports | Approving such a request fails |
| `NetBoxTable.configure` | `table_styling.py` | Mark pending rows in every list | Logs a warning, no marks |
| `RackElevationSVG._setup_drawing`, `_draw_device`, `draw_face` | `rack_styling.py` | Mark pending devices in rack elevations | Logs a warning, no marks |
| `--tblr-*` colors in `netbox.css` | `theme_colors.py` | Color pending devices in rack elevations | Logs a warning if the file can't be read; the marks have no colors |
| `extras.views.render` and `NotificationTable` | `notification_by.py` | Say who did it in notifications | Logs a warning, no names |
| Copy of `htmx/notifications.html` | `templates/.../inc/notifications.html` | The same, in the bell's menu | Compare it with NetBox's own and copy its changes |
| Changelog and journal views in `registry['views']` | `views/requests.py` | Apply the request page's access rule to its tabs | Check that both tabs still refuse a user without access |

## Plugin settings

Always read a setting with `plugin_settings.get_setting(key)`, never NetBox's
`get_plugin_config()`: a value saved on **Change Approval → Settings** (a
`PluginSetting` row) overrides `configuration.py`, and only `get_setting()`
knows that. Saved values are read when used (cached for one web request at
most), never at startup, so a change applies at once in every process and in
the worker. Saving a value equal to `configuration.py`'s deletes the row, so
the table only holds real differences.

`check_settings()` is a Django system check that warns about wrong values in
`configuration.py`. It runs with `manage.py` commands, not under gunicorn, so
code reading a setting must cope with a wrong value too.

To add a setting, add a `Setting` to `plugin_settings.SETTINGS` (key, label,
help text, kind) and a default in `__init__.py`'s `default_settings`; the page
picks it up.

`exempt_models` is deliberately not in `SETTINGS`. It is read once at
`ready()` to decide which models get wired up, and it is the emergency off
switch, so it has to work when the plugin's table or pages are broken, and a
database value must never override it.

## Change sets reuse batches

A change set is a named, user-owned `batch_id`. While a set is active for a
user, `changesets._join` gives each of their new change requests the set's
`batch_id`, so everything built for bulk actions (one inbox item, one
notification, deciding all at once, `views.common._batch_targets()`) works for change
sets unchanged. The only new rule is the draft: requests in a draft set are
left out of approver queues, inboxes and notifications
(`changesets.draft_batch_ids()`, hooked into `permissions.py` and
`notifications.py`) until **Submit** sends them.

## Why field-level, not DRF serializers

By the time `ApprovalGateValidator.validate()` runs, Django's `ModelForm` has
already called `construct_instance()` — every scalar and FK value from the form
is already set on the in-memory instance's attributes. NetBox's own
`NetBoxModelForm` additionally stashes pending many-to-many values on
`instance._m2m_values` specifically so custom validators can see them (look at
`CustomValidator._get_instance_attr` in NetBox core — this isn't a plugin-side
hack, NetBox built this for exactly this use case).

So "snapshot the new state" is just "read `instance`'s own attributes", and
"apply an approved change" is just "set those attributes on a fresh/fetched
instance and call `.full_clean()` + `.save()`" — the same thing every NetBox
`ModelForm` already does. Driving a generic DRF serializer per model instead
would mean fighting every model's custom `create()`/`update()` overrides,
nested writable fields, and serializer-specific validation quirks — fragile
across hundreds of heterogeneous models. Tags (`django-taggit`) need no
special case: NetBox puts them in `_m2m_values` like any other many-to-many
field. They're applied as `Tag` objects, since taggit's `set()` refuses bare
pks. Bulk edit's "Add ..."/"Remove ..." fields are folded into `_m2m_values`
before validation by `bulk.py`, since NetBox itself only applies them after
the save.

Type coercion on the way back in (`_coerce` in `serialization.py`) uses each
Django field's own `.to_python()` — the same method Django forms use to turn a
submitted string back into a `date`/`Decimal`/etc. — rather than hand-rolling
per-type parsing.

## Why the validator isn't in `CUSTOM_VALIDATORS`

`CUSTOM_VALIDATORS` is one of NetBox's dynamic, DB-backed `Config`
parameters, but `Config.__getattr__` checks `hasattr(settings, ...)` *first*.
Up to 0.5.4 the plugin appended its validator to `settings.CUSTOM_VALIDATORS`
at startup, so the value from Configuration Revisions was never read and the
field was locked in NetBox's revision form.

NetBox runs `CUSTOM_VALIDATORS` from a `post_clean` receiver
(`extras.signals.run_save_validators`). `discovery.wire_up_gated_models()`
connects a second `post_clean` receiver for each gated model, which calls
NetBox's own `run_validators()` with our validator. `settings` stays
untouched, so both `configuration.py` and Configuration Revisions work as in
plain NetBox. NetBox's receiver is connected at import, before plugins are
ready, so the operator's validators still run before ours.

## NetBox's `Group` is not Django's `Group`

Caught by deploying against a real instance (NetBox 4.7): `ApprovalRule.
approver_group` and `ChangeRequest.approver_group` must be FKs to
**`users.Group`**, NetBox's own standalone group model
(`users/models/users.py`) — not `django.contrib.auth.models.Group`. NetBox
replaced the stock one outright (it adds a `description` field and ties into
`ObjectPermission`); `User.groups` and the Admin UI populate `users.Group`
specifically, and assigning a `django.contrib.auth.models.Group` instance to a
NetBox user's `.groups` raises `TypeError` immediately (Django's M2M descriptor
checks the exact model, not just table compatibility). If you're adding a new
FK to a group anywhere in this plugin, import `Group` from `users.models`, not
`django.contrib.auth.models`.

## Delete gating and the transaction problem

Caught by running the test suite against a real instance, not by reasoning
about it up front: a pending (non-auto-approved) delete's `ChangeRequest` is
deliberately **not saved** inside `signals.gate_delete` / `gating.gate()`.

NetBox's delete collector (`netbox/models/deletion.py`) wraps the entire
`pre_delete` signal dispatch — where our gate runs — in its own
`transaction.atomic(savepoint=False)`. If we saved the `ChangeRequest` there
and then raised to abort the delete, that raise rolls back *the whole atomic
block*, taking our own just-saved row down with it: the delete gets aborted
(correct) but the record that it was ever queued vanishes too (wrong — no
audit trail, nothing for an approver to act on).

The fix: `gate()` returns the `ChangeRequest` **unsaved** for this case, it
rides along on the `ChangeApprovalRequired` exception, and
`ChangeApprovalMiddleware.process_exception()` is where it actually gets
`.save()`d — by the time an exception reaches a middleware's
`process_exception` hook, the atomic block that raised it has already finished
rolling back, so this is a fresh, independent write, unaffected by that
rollback. In a real request (no surrounding `ATOMIC_REQUESTS` or explicit
`transaction.atomic()` around the view — confirmed absent in NetBox's
`ObjectDeleteView`/`BulkDeleteView`), that atomic block is the outermost one on
the connection, so this is also exactly why `tests/test_validators_and_signals.
py`'s `GateDeleteSignalTests` uses `TransactionTestCase` instead of `TestCase`:
plain `TestCase` wraps every test in its *own* outer atomic, which would make
even a *correctly* rolled-back delete poison every assertion after it — an
artifact of the test wrapper, not of production behavior.

**REST API updates work the same way.** Since 4.7.4, NetBox's
`NetBoxModelViewSet.update()` runs retrieval, validation and save in one
`transaction.atomic()`, so a request saved by the validator is rolled back
with the update. For those, `gate()` also returns the `ChangeRequest` unsaved
and `process_exception()` saves it. Inside `public.batch()` the validator
raises a `ValidationError`, which never reaches the middleware, so there the
request is still saved at once.

The same reasoning is why auto-approved deletes and creates are handled
differently from auto-approved updates. An auto-approved **update** calls
`ChangeRequest.apply()`, which performs the write via a *separate*
reconstructed instance (`serialization.apply_update`), so aborting the
original in-flight save afterward is safe — `gate()` returns a saved
`ChangeRequest` and the validator raises to block the duplicate write. For a
**delete**, that "separate" write would mean calling `.delete()` again on the
*same row*, re-entrantly, from within its own `pre_delete` signal — collector
state isn't designed for that. For a **create**, there's no "separate"
instance to speak of — the whole point of the CREATE path is that the
original save *is* the approved write (see "Create is different", below).
So both auto-approved delete and auto-approved create just log a
`ChangeRequest` (`status=applied`) and return `None`, letting the original
write already in flight proceed as the approved action, instead of calling
`apply()` at all.

## What rejecting a new object removes

Deleting the object cascades to whatever points at it.
`components.others_objects_inside()` collects that first, and
`_remove_created_object()` raises `CreatedObjectInUse` if any of it isn't part
of the request. Components of a new device or VM are part of it, unless they
are older than the device or have a request of their own.

## Changes without a user

`gate()` lets everything through when no logged-in user is behind the change:
`manage.py` commands, `nbshell`, migrations and NetBox's own housekeeping.

## Secret fields

`serialization.is_secret()` recognizes password and shared key fields by name.
The stored diff keeps the value, since applying needs it. Anything that shows
or sends a diff must use `diff_display` or `serialization.masked_diff()`.

## Create is different: written immediately, not queued

Every other action in this plugin follows "capture a diff → abort the write →
apply it later on approval." **Create does not.** The reason is concrete: if a
pending create were invisible until approved, a second person browsing Racks
(or Devices, or IPs) while the first request is still waiting has no way to
know it exists, and creates a duplicate. There's no equivalent risk for
update/delete — the object they'd be looking at already reflects its current,
real state regardless of a pending change.

So for CREATE, `gating.gate()` does not return a `ChangeRequest` to abort the
write. Instead it stashes an **unsaved** `ChangeRequest` on
`instance._nbca_pending_create` and returns `None` — telling the validator
"let this save proceed exactly as given." The form's own `.save()` runs
normally, Django's `post_save` signal fires, and
`signals.finish_pending_create()` (connected in `signals.connect()` alongside
the delete gate) is where the second half happens: the marker is popped off
the instance, and the `ChangeRequest` gets the real `object_id` and is saved.
List views show the object as pending via the row outline (`table_styling.py`).
(Earlier versions also tagged it "Pending Approval"; migration 0004 removes
that tag.)

Because the object is already real, `ChangeRequest.apply()` for a CREATE does
no write at all — it just closes the request. `ChangeRequest.reject()` for a
CREATE has to do the opposite of every other action: since something *was*
actually written, rejecting it means deleting that real row, or it would be
stuck behind a closed, un-actionable request forever.

The object-lock check (`ChangeRequest.is_object_locked()`) runs identically
for a pending create as for anything else — once created, the object can't be
edited again until the create itself is decided.

One side effect worth calling out, since it answers a question that comes up
naturally: writing the object for real immediately means NetBox's *own*
validation (uniqueness constraints, `full_clean()`, DB constraints) runs
against a real row from the moment of creation — e.g. two people racking a
device in the same rack unit while both are still "pending" will have the
*second* placement rejected by NetBox's own rack-fit validation, not just by
this plugin's duplicate-prevention intent. The tag is a visibility aid, not
the only thing standing between two conflicting creates.

**Exception: objects that act on their own.** A new permission, user or event
rule would work before anyone approved it. `holding.py` saves these switched
off (or, for groups, without members and permissions) and the diff keeps what
was asked for. A new type of object with such an effect belongs in its
`SWITCHES` or `MEMBERSHIPS`. `test_all_objects` fails when a new NetBox version
adds a type that is neither gated nor listed as an exception.

## Retraction: a fourth status, not a REJECTED alias

`ChangeRequest.retract()` (`views.decisions.ChangeRequestRetractView`) lets the original
submitter withdraw their own still-pending request. It could have reused
`reject()` and the existing `REJECTED` status — the write-side handling is
identical (CREATE deletes the object, UPDATE/DELETE just close the request,
same as `reject()`) — but `RETRACTED` is a distinct `StatusChoices` value on
purpose: `REJECTED` means an approver looked at it and said no; `RETRACTED`
means the submitter changed their own mind before anyone decided. Collapsing
those into one status would lose that distinction in the audit trail (and in
any Event Rule conditions an operator sets up against `status` — see
"Notifications" above) for no real benefit.

The permission check is the inverse of approve/reject's: `_can_decide()`
checks approver-group membership; `ChangeRequestRetractView.check_permission()`
checks `change_request.submitted_by_id == request.user.pk` instead — a
different base-class override, not a variant of the same check. Same
deferred-to-the-view pattern as approve/reject's buttons (see tables.py's
`_DECISION_BUTTONS` comment): the Retract button shows on any pending row
regardless of who's viewing it, and the view itself redirects with an error
if you try to retract someone else's request.

## The locking model

"At most one pending `ChangeRequest` per object" is enforced *twice*, on
purpose:
- In application code (`ChangeRequest.is_object_locked()`, checked at the top
  of `gate()`), so a second editor gets a clean, friendly error instead of a
  database error.
- As a partial `UniqueConstraint` in the database
  (`nbca_unique_pending_change_per_object`, condition `status='pending'`), as
  the actual source of truth under concurrent requests — the application-level
  check has a TOCTOU race under concurrent submissions; the constraint is what
  actually prevents two pending requests existing for the same object. `NULL`
  `object_id` (pending *creates*) are correctly never constrained against each
  other — they're distinct not-yet-created objects, not the same row.

## Redirecting after a gated create

NetBox's generic `ObjectEditView` redirects to the newly-created object's own
detail page on success unless the request carried a `return_url`. For a gated
create, landing on a list instead lets someone add several objects in a row
without each one bouncing them off to a single-object page. There's no
per-model view to hook for this — creates for arbitrary gated models go
through whatever `ObjectEditView` subclass that model's own app (or another
plugin) defines — so `ChangeApprovalMiddleware` handles it generically: on a
GET to any gated model's add view with no `return_url` already present, it
redirects once to the same URL with `?return_url=<wherever the Referer header
says the user came from>` appended. NetBox's own form/view then honors that
`return_url` for both the Cancel button and the post-save redirect, with zero
further plugin code.

One gotcha worth knowing if you touch this: NetBox's own redirect-safety check
(`utilities.request.safe_for_redirect()`, called from every generic view's
`get_return_url()`) is `url_has_allowed_host_and_scheme(url, allowed_hosts=None)`
— passing `allowed_hosts=None` doesn't mean "any host is fine," it means *no*
host is ever acceptable, so it rejects **any absolute URL outright**, even one
pointing at the exact same host. Only a relative (path [+ query]) URL passes.
`_redirect_add_with_return_url` validates the Referer is same-origin using our
*own* `url_has_allowed_host_and_scheme(referer, allowed_hosts={request.get_host()})`
call (which, unlike NetBox's, does accept an absolute URL on a matching host),
but then strips the scheme/host via `urlparse` before handing it to NetBox as
`return_url` — otherwise NetBox's stricter check silently discards it and
falls back to the created object's own page, exactly the redirect this is
trying to avoid. (Caught live: a first version passed the raw absolute Referer
through, and it "worked" in one manual test purely by coincidence — the
fallback list-view URL happened to match the intended return_url. A second
test using a Referer with a distinguishing query string and inspecting the
actual redirect `Location` header, not just scanning for success, caught it.)

## Bulk actions

`ChangeApprovalMiddleware.__call__` resolves the current request's URL itself
(via `django.urls.resolve`) *before* calling `get_response()`, because
`request.resolver_match` isn't populated this early in the middleware chain —
the normal `process_view` hook would run too late to wrap the whole view
execution in a context manager. If the resolved view is one of NetBox's
`BulkEditView`/`BulkDeleteView`/`BulkImportView`, a fresh UUID is opened via
`context.batch_scope()` for the duration of the request. Every object that
bulk action touches gets its own `ChangeRequest` row (so locking and per-object
diffs stay simple), but all of them share that one `batch_id` — the approval
queue groups them, and approving/rejecting iterates every pending row sharing
the batch at once (`views.common._batch_targets()`).

## Notifications and events

`ChangeRequest` is a `NetBoxModel`, so NetBox's own `object_created` and
`object_updated` Event Rules work on it as on any other object.

`notifications.py` adds event types of its own ("Change request approved",
...). `register_event_types()` registers them with NetBox at startup, and
`notify()` creates the bell notifications and queues the event, so an Event
Rule can send exactly those to a webhook with the recipients in its data. New
kinds of news need an event type there, a `notify()` call where it happens, and
a row in the table in `docs/usage.md`.

## The top-level nav tab, and why the ticker moved to the Approvals page

`navigation.py` exports `menu` (a `netbox.plugins.PluginMenu`), not the more
common `menu_items` (a flat tuple). `PluginConfig._load_resource()` treats
these as two different resource names (`'menu': 'navigation.menu'` vs.
`'menu_items': 'navigation.menu_items'`) — a flat `menu_items` gets nested
under the generic "Plugins" dropdown via `register_menu_items()`, while a
`PluginMenu` assigned to `menu` gets its own top-level entry next to
"Organization"/"IPAM" via `register_menu()`. `__init__.py`'s `PluginConfig`
must point at whichever one you actually define — it previously pointed at
`'navigation.menu_items'`, which would now resolve to nothing if `navigation.py`
only exports `menu`.

There used to be an `ApprovalTicker` extension here too (`PluginTemplateExtension.
navbar()`, `models=None` so it rendered in the global top-right navbar icon
tray on every page — see `_get_registered_content` in NetBox core, which looks
up extensions registered under the `None` key for that specific hook). It's
gone now: the pending-count badge moved to `views.ApprovalsQueueView`'s own
page title instead (`get_extra_context()` returns `pending_count`;
`templates/changerequest_approvals.html` overrides `object_list.html`'s
`title` block to show it as a pill next to "Approvals").

This wasn't just a style choice — it's a hard constraint. `PluginTemplateExtension`
only exposes `head()`, `navbar()`, and a handful of object-list/detail-page
regions (`list_buttons()`, `buttons()`, `alerts()`, `left_page()`,
`right_page()`, `full_width_page()`); there is no hook for injecting dynamic,
per-request content into the sidebar/nav tree itself. That tree (rendered by
`utilities/templates/navigation/menu.html`) is built once from the static
`PluginMenu`/`PluginMenuItem` objects at Django startup and reused for every
request — `PluginMenuItem.link_text` is a plain string, not a callable, and
NetBox core's own nav (`netbox/navigation/menu.py`) has no precedent for a
dynamic badge inside it either. So "move the ticker onto the tab" could only
mean *the page you reach by that tab*, not the tab control itself — which is
what this does.

## Two ways to switch approval off, on purpose

- **"Skip approval" Approval Rules** are checked inside `gate()` on every
  call (`gating._first_matching_rule`), so enabling or disabling one takes
  effect on the next request, with no restart. This is the normal way.
- **`PLUGINS_CONFIG['exempt_models']`** is read once at `ready()` by
  `discovery.iter_gated_models()`. Listed models get no validator and no
  `pre_delete` receiver at all, so `gate()` never runs for them. It needs a
  restart and is meant as an emergency off switch.

(Earlier versions also had a separate Exempt Models table; migration 0005
copied it into Approval Rules and 0008 removed it.)

## The dashboard widget, and two things that aren't bugs in this plugin

`widgets.py`'s `ApprovalsWidget` is a custom `extras.dashboard.widgets.
DashboardWidget` — registered via `@register_widget` the same way NetBox's own
`NoteWidget`/`ObjectListWidget`/etc. are, imported once from `__init__.py`'s
`ready()` purely to trigger that decorator. Unlike pointing NetBox's generic
`ObjectListWidget` at `ChangeRequest` (which works fine — confirmed live, it's
a real option in the picker), this one scopes to "routed to me, still pending"
via `permissions.approver_queue()` and links straight to approve/reject, which
is the actual point of putting this on a dashboard (the original request: a
widget to "approve right from there").

Two real failures surfaced while building and testing this, neither of them
bugs in this plugin's gating logic — both are NetBox-core dashboard quirks
worth knowing if you touch this file again:

**`DashboardWidget.__str__` requires an actual `str`, not a lazy translation
proxy.** It returns `self.title or self.__class__.__name__` with no
`str()`/`force_str()` wrapper. `self.title` comes from `default_title` if no
custom title was set — if that's assigned via `gettext_lazy`, Python's own
`__str__` dunder protocol rejects the lazy proxy outright the first time
anything calls `str()` on a widget instance: `TypeError: __str__ returned
non-string (type __proxy__)`. NetBox's own `extras/dashboard/widgets.py`
avoids this by importing the *non-lazy* `gettext as _` for every widget class
in that file — `widgets.py` here matches that for the same reason, not as a
general style preference (contrast with everywhere else in this plugin, which
correctly prefers `gettext_lazy` for anything evaluated at class-definition
time, per normal Django practice).

**A `Dashboard.config`/`Dashboard.layout` desync silently discards the entire
custom dashboard.** `Dashboard.get_layout()` iterates `self.layout` and does
`self.config[item['id']]` for each entry with no existence check — a `layout`
entry whose `id` no longer has a matching `config` key raises `KeyError`.
`HomeView.get()` wraps the *whole* `get_layout()` call in a bare `except
Exception`, and on any failure **silently falls back to the stock default
dashboard** for that request, with nothing worse than a vague "There was an
error loading the dashboard configuration" flash message — no indication
*which* widget, or that the user's actual custom dashboard (every widget they
ever added) is still sitting there in the DB, intact, just inaccessible until
the desync is fixed. Hit this firsthand mid-session: manually removing a
widget via `dashboard.config.pop(id)` in a Django shell (rather than
`Dashboard.delete_widget(id)`, which correctly updates *both* `config` and
`layout` together) left a dangling `layout` entry, and every subsequent
homepage load for that user silently reverted to defaults — which is also a
plausible explanation for "I can't see/add an approvals widget" style reports
in general: it doesn't take a plugin bug, just one inconsistent edit, for a
user's whole dashboard to vanish behind a generic error message. If you ever
need to manipulate `Dashboard.config`/`.layout` directly (tests, data fixes),
use `add_widget()`/`delete_widget()`, never edit either collection alone.

## Long-term data lifecycle, and what happens if you uninstall this

Change requests stay in `ChangeRequest` until pruned:
`manage.py prune_change_requests --older-than DAYS` deletes finished ones
(applied, rejected, retracted, expired) whose end (`decided_at`, else
`applied_at`, else `submitted_at`) is older than that. It keeps pending and
sent-back requests and applied ones with open field work. A plain ORM
delete is enough: NetBoxModel's generic relations take the request's
notifications, bookmarks, subscriptions, journal entries and tags with it.

**Seen revisions.** The approve form's `seen` field holds the revision of
every request it covers (`approvals.format_revisions()`), and links to it
carry what their page showed. `approvals.approve()` compares them under the
row lock, also when a background job makes the decision, and approves nothing
if one differs. A request missing from `seen` counts as not seen.

**Approver groups.** `ApprovalRule.approver_group` is `PROTECT`: a group a
rule routes to can't be deleted until the rule moves to another group.
`ChangeRequest.approver_group` is `SET_NULL` and the request keeps the
group's name in `approver_group_name` (`approver_group_label` shows it), so
old requests never pin a group. Requests still waiting on a group (pending or
sent back) do: `signals.protect_open_requests_group` raises `ProtectedError`,
which NetBox's delete views and API show like any other protected delete.

**Links to NetBox's own tables have no database constraint.** Every FK from
this plugin to another app (users, groups, object types, sites, racks) is
`db_constraint=False` (migration 0020). Django still applies `on_delete` while
the plugin is installed. Once it is removed with its tables kept, nothing in
the database stops NetBox from deleting a user, group, site, rack or object
type the old rows point at. If the plugin is installed again, `repair.py`
(run after every `migrate`) clears those dangling links, or deletes the row
for a `CASCADE` link. New FKs to other apps need `db_constraint=False` too;
`test_removal` checks the database for any constraint that slipped through.

**If a gated model itself goes away** (the plugin or app that defined it gets
uninstalled, or a future NetBox version drops it) and someone runs Django's
`remove_stale_contenttypes`, every `ChangeRequest` for that model's content
type is deleted too — `ChangeRequest.content_type` is a real FK to
`contenttypes.ContentType` with `on_delete=models.CASCADE` (it has to be, see
"Create is different" above re: the `contenttypes.E004` system check), and
`remove_stale_contenttypes` deletes the `ContentType` row once the model is
gone. That cascades silently; there's no warning.

**The object the request is *about* can disappear without any of this
breaking**, though — `object_id` is a plain integer (GenericForeignKey doesn't
support a real DB-level FK constraint across arbitrary target tables), so a
later DELETE of that object doesn't touch old `ChangeRequest` rows at all.
`target_object` just resolves to `None` from then on, and the UI already
accounts for that (`changerequest.html`: falls back to `object_repr`, the
string snapshot captured at submission time). User links are `SET_NULL`, and
each one has a `<field>_name` copy of the username (`models.KeepsUserNames`,
filled on save, and by `signals.keep_names_of_deleted_user` for rows saved
with `update()`). Show `<field>_label`: the user, or their kept name once
they are deleted.

**Uninstalling the plugin entirely** — removing it from `PLUGINS`, uninstalling
the package — stops all gating immediately, but doesn't touch the database by
itself. Run `manage.py prepare_change_approval_uninstall` first: NetBox's Notifications,
Bookmarks and Subscriptions tables prefetch each row's `object`, and a row
whose content type has no model class any more makes that prefetch fail (500
on the whole page); a dashboard config naming an unregistered widget class
fails to load the same way. The plugin's in-memory patches (the "By" column,
the bell's template) need no cleanup: they're gone with the plugin. Leftovers
that stay either way:
- Any `ChangeRequest` for a pending **update or delete** at that moment just
  never gets applied. The original edit/delete was blocked and stays blocked
  forever (nothing errors — the object just keeps whatever state it already
  had). Reapplying it, if still wanted, is a manual job.
- Any object that was mid-flight on a pending **create** simply stays, as a
  normal object (nothing marks it as pending once the plugin is gone).
- The plugin's DB tables (`ChangeRequest`, `ApprovalRule` and the approval
  and comment tables) are **not** dropped automatically. Without running
  `python manage.py migrate netbox_change_approval zero` first, they're left
  behind as dead weight. Nothing breaks: they have no database constraint
  on NetBox's tables (see above), so NetBox can still delete anything they
  point at. Running
  that reverse migration *does* cleanly drop them — but with no built-in
  export step first, that's permanent deletion of however many years of
  approval history existed. Export anything worth keeping before reverse-
  migrating, not after.
- `prepare_change_approval_uninstall` deletes permissions that only cover this plugin's
  object types (the auto-managed `is_approver_sync` one included) and takes
  its types off mixed ones. A `bypass_approval` action an admin added to a
  permission for other object types stays: it does nothing once the plugin
  is gone.

None of this is unique to bad design so much as an inherent consequence of
"every change, forever, for audit purposes" — the fix for the parts that are
genuinely a problem (retention policy, a clean uninstall/export path) is future
work, not something this version does.

## Migrations

Generate migrations with `makemigrations` against a running NetBox with the
plugin installed, and check for drift before committing:

```bash
python manage.py makemigrations netbox_change_approval --check --dry-run
```

CI runs the same check. Notable history: 0005 copied the three older rule
tables (routing rules, auto-approval rules, exempt models) into
`ApprovalRule`, and 0008 dropped them. 0010 adds `ApproverAbsence`, 0011
`WorkTask`, 0012 `ChangeSet` and 0013 `PluginSetting`.

Removing a model needs care: NetBox's change log, bookmarks, notifications
and subscriptions point at content types with `PROTECT`, so NetBox's
`remove_stale_contenttypes` fails on startup unless a migration deletes those
rows first (see 0009).

## Running tests

From within a NetBox checkout with this plugin installed in editable mode:

```bash
python manage.py test netbox_change_approval
```

Add `--keepdb` to reuse the test database between runs. Only one test run
can use that database at a time; two at once block each other.

`tests/utils.py` has two small helpers (`fake_request`, `grant_bypass`) used
throughout — `fake_request` wraps NetBox's own `NetBoxFakeRequest` (the same
fake-request object NetBox's own test suite uses for `CustomValidator` tests),
and `grant_bypass` creates an `ObjectPermission` exactly the way an operator
would via the UI.

One thing to know if you add tests that call `serialization.apply_update` /
`apply_delete` directly (there is no `apply_create` — see "Create is
different" above, a create's data is already live by the time anything would
call it): those functions call `full_clean()`/`.delete()` themselves, which
re-enters the gate. In production they're only ever called from
`ChangeRequest.apply()`, which wraps them in `context.applying_change_on()`
for exactly that reason — do the same in any test that calls them standalone,
or you'll recursively queue a second pending change instead of actually
applying the first one.

Style: `ruff check .` with the settings in `pyproject.toml`.

Text users see goes through gettext (`_('...') % {...}`, never an f-string).
The plugin ships no translations yet.

## CI and releases

`.github/workflows/test.yml` tests pull requests on the newest supported
NetBox. Run it by hand from the Actions tab before a release: it then tests
the oldest one too. To release, set the version in `pyproject.toml` and
`__init__.py`, date the changelog entry, and update the tag in the install
commands. After the merge, tag it `vX.Y.Z` and publish a GitHub release with
the changelog entry as its text.

## Roadmap / known gaps

- **Queuing REST API bulk writes.** API writes are gated (NetBox's
  `ValidatedModelSerializer.validate()` calls `full_clean()`, so the validator
  runs; deletes hit `pre_delete` as usual). The middleware answers API requests
  with JSON (202/409) instead of a redirect. API creates validate a throwaway
  copy of the object, so the pending create is handed over on the request
  (`gating.stash_pending_create`). Bulk API update/delete runs in one
  transaction that NetBox rolls back when any object fails, which would take
  queued requests with it, so those objects are refused instead
  (`BatchCollector.REFUSE`). Queuing them would need per-object savepoints in
  NetBox's `perform_bulk_update`/`perform_bulk_destroy`.
