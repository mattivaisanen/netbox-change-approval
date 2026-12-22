# Configuration

All settings live under `PLUGINS_CONFIG['netbox_change_approval']` in your
NetBox `configuration.py`.

| Key | Type | Default | Description |
|---|---|---|---|
| `default_approver_group` | str | `'Change Approvers'` | Name of the NetBox `Group` (`users.Group`) the **Default rule** (bottom of Change Approval → Approval Rules) starts with when it is created, and its fallback while it leaves the approver group blank. Set the group on the Default rule instead. If no such group exists, changes are still queued but only superusers can decide them. |
| `exempt_models` | list[str] | `[]` | Emergency off switch: models the plugin doesn't touch at all, as `'app_label.model_name'` strings (e.g. `'dcim.cable'`). Needs a restart; for normal use prefer a "Skip approval" Approval Rule. Applies in addition to this plugin's own models, which are always excluded regardless of this setting. |
| `expire_pending_after_days` | int or None | `None` | Only the starting **Expire after (days)** of the Default rule when it is created. Set expiry on the Default rule instead. |
| `pending_row_style` | str | `'by_action'` | How pending objects look in object lists and rack elevations: `'by_action'` (green new, blue edit, red delete, with the requested values) or `'outline'` (a single yellow outline). |
| `group_components_with_parent` | bool | `True` | While a new device or VM waits for approval, its interfaces, ports, bays, modules, inventory items, VM disks and IP/MAC addresses on its interfaces belong to its request instead of getting their own. `False` gives each its own request again. |
| `work_sheets` | bool | `True` | Field work: approved changes that need work on site (mounting a device, patching a cable, configuring an IP address, ...) become tasks in the **Field work** section of the Approval Inbox, with a printable work sheet by rack. `False` turns it off. |
| `change_sets` | bool | `True` | Change sets (Change Approval → Change Sets): collect several changes and submit them for approval as one item. `False` turns them off. |
| `scheduled_approvals` | bool | `True` | Approvers can give an **Apply at** time when approving. `False` hides it; requests already scheduled still apply at their time. |
| `send_back` | bool | `True` | Approvers can send a request back to its submitter for changes. `False` hides **Send Back** (Reject still works); requests already sent back can still be revised. |
| `comments` | bool | `True` | Comments on change requests. `False` hides the comment box; earlier comments stay visible. |
| `stand_ins` | bool | `True` | Out of Office page: an away approver's delegate decides for them. `False` closes the page and delegates stop deciding. |
| `notifications` | bool | `True` | NetBox notifications (the bell) from this plugin. `False` sends none; Event Rules (webhooks) still run. |
| `widget_drawings` | bool | `True` | Show an animated drawing in the Pending Approvals widget when no requests are waiting. `False` shows only the line of text. |
| `status_changes` | bool | `True` | Edits that change only an object's status (for example planned to active) apply at once without approval, unless a "Needs approval" rule other than the Default rule matches. NetBox's change log still records them. Edits that change the status together with other fields, and status changes on an object with a pending request, still go through approval. `False` makes status changes need approval too. |
| `background_threshold` | int or None | `20` | Approving or rejecting at least this many changes at once runs as a NetBox background job, so a big decision can't time out. `1` runs every decision in the background; `None` or `0` never. Also on the Settings page. |
| `netbox_url` | str | `''` | NetBox's address as users reach it, e.g. `https://netbox.example.com`. Puts full links (`link`) in webhook data; see [webhooks.md](webhooks.md). Only in `configuration.py`. |
| `webhook_message` | str | see below | Jinja2 template of the webhook `message` text, also editable on the Settings page. See [webhooks.md](webhooks.md#changing-the-message). |

Example:

```python
PLUGINS_CONFIG = {
    'netbox_change_approval': {
        'exempt_models': [
            'dcim.cable',
        ],
        'pending_row_style': 'by_action',
        'group_components_with_parent': True,
        'work_sheets': True,
        'change_sets': True,
    },
}
```

`manage.py` commands such as `migrate` print a warning for a wrong value in
`configuration.py`. The plugin then uses a safe value instead: a wrong
`exempt_models` entry, for example, never turns approval off.

## Changing settings in NetBox

Superusers can change every setting above except `exempt_models` and
`netbox_url` on **Change Approval → Settings**, without editing `configuration.py` or
restarting NetBox:

- `configuration.py` (or the plugin default) gives each setting its value.
- A value saved on the page overrides it. The page labels each setting
  *Saved here*, *From configuration.py* or *Default*, and for a saved value
  shows who saved it, when, and what `configuration.py` says.
- **Use configuration.py** next to a saved value removes it, so the setting
  follows `configuration.py` again. Saving a value that means the same as
  `configuration.py`'s also removes the saved value, so only real differences
  are kept.
- Changes take effect at once in every NetBox process and the background
  worker. Saved values are read when used (once per web request), not at
  startup.
- Changing a setting doesn't itself need approval.
- Only superusers see the page (it's in the Change Approval menu for them
  only).

The default approver group, approvals needed, reason required and expiry for
changes no rule matches are not settings: they are the **Default rule** at the
bottom of **Change Approval → Approval Rules**. Upgrading moves the values in
effect (saved on the settings page, else `configuration.py`) into that rule.

`exempt_models` stays `configuration.py`-only. It is the emergency off switch:
it decides at startup which models the plugin touches at all, and it has to
work even when the plugin, its database table or its pages are what's broken.
A value saved in the database must never be able to override it. The settings
page shows it read-only.

## Things configured in the NetBox UI, not here

These are deliberately **not** `configuration.py` settings — they're ordinary
NetBox-managed data so they can change without a restart, and because they
reuse infrastructure NetBox already has a UI for:

- **Bypass permission** — Admin → Permissions (a standard `ObjectPermission`
  with the custom action `bypass_approval`). See
  [Letting specific users skip approval entirely](usage.md#letting-specific-users-skip-approval-entirely).
- **Approval rules** — Change Approval → Approval Rules. Who approves what,
  and what is auto-approved or skipped. Rows in the `ApprovalRule` table.
- **Delegates** — Change Approval → Out of Office. Each approver names
  their own delegate and the days they're away. See
  [Backup approvers](usage.md#backup-approvers).
- **Notifications** — Operations → Event Rules, against the `Change Request`
  object type. See
  [Getting notified of pending changes](usage.md#getting-notified-of-pending-changes).

## Custom validators

The plugin checks creates and updates with its own validator, which runs
after NetBox's `CUSTOM_VALIDATORS` for the same object. It doesn't add itself
to the `CUSTOM_VALIDATORS` setting, so your own validators keep working
wherever you define them:

- in `configuration.py`, or
- in a Configuration Revision (**Admin → Configuration History**, no restart
  needed).

As in NetBox itself, a `CUSTOM_VALIDATORS` value in `configuration.py` takes
precedence over Configuration Revisions. If one of your validators rejects a
change, NetBox shows its error and no change request is created.

Versions before 0.5.5 wrote `CUSTOM_VALIDATORS` at startup, so validators set
in Configuration Revisions were ignored and the field could not be edited
there.
