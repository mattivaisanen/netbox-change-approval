# netbox-change-approval

Nobody changes NetBox alone. With this plugin, an edit made in NetBox waits
until someone else has looked at it and approved it. It is for teams where
NetBox must stay correct and a second pair of eyes is needed: network and
data center teams with many editors, or rules that call for sign-off.

You keep using NetBox's normal forms. There are no branches to create or
merge.

![A request to add a device, with its fields and the Approve, Send Back and Reject buttons](docs/images/change-request.png)

## What it does

- **Edits and deletes** wait in a queue. The object stays as it was, shows
  "Waiting for approval" and is locked until someone decides.
- **New objects** appear at once, so nobody adds them twice, but are marked
  as pending. Rejecting one removes it again.
- **Approvers** see each changed field, before and after, and approve, reject
  or send the request back. Nobody can approve their own request.
- **Approval rules** choose who approves what, how many approvals are needed
  and which changes go through by themselves.
- **Inbox and dashboard widget** show what is waiting for you.
- **Change sets** collect many changes and send them as one request.
- **Scheduled changes** apply at a time the approver picks.
- **Delegates** decide for approvers who are away.
- **Field work** turns approved changes into a printable task list.
- **Notifications** in NetBox, and by e-mail, Teams or webhook.
- **REST API** (read-only) for dashboards and reports.
- **Trusted users** can be given a permission to skip approval.

Nearly all objects in NetBox and in other plugins are covered, users and
groups included, in the web pages, the REST API, background jobs and custom
scripts. A few types are not, and neither are `manage.py` commands and `nbshell`: see
[what needs approval](docs/usage.md#what-gets-gated).

## Requirements

- NetBox 4.7 or later (tested on 4.7.0 and 4.7.7). On an older NetBox the
  plugin is skipped with a warning and NetBox starts without it. **Changes
  then go through without approval.**
- NetBox's background worker, for scheduled changes, expiry and large
  approvals.
- No other plugins. It works alongside
  [netbox-branching](docs/installation.md#with-netbox-branching).

## Installation

The plugin changes how every edit in NetBox is saved, and removing it takes a
few steps, so read [Uninstalling](#uninstalling) first.

Install it into NetBox's Python environment:

```bash
source /opt/netbox/venv/bin/activate
pip install git+https://github.com/mattivaisanen/netbox-change-approval.git@v0.7.4
```

Turn it on in `configuration.py`:

```python
PLUGINS = ['netbox_change_approval']

PLUGINS_CONFIG = {
    'netbox_change_approval': {
        # The NetBox group whose members approve changes.
        'default_approver_group': 'Change Approvers',
    },
}
```

Update the database, then restart NetBox and its worker:

```bash
cd /opt/netbox/netbox
python manage.py migrate
sudo systemctl restart netbox netbox-rq
```

Create the group under **Admin > Groups** and add your approvers to it.

## Upgrading

Read the [changelog](CHANGELOG.md), then install the new version by its tag,
run `migrate` and restart, as above.

## Uninstalling

Do this in order. Without step 2, some NetBox pages stop working once the
plugin is gone.

1. Decide all pending requests. Undecided edits and deletes are lost, and
   undecided new objects stay as normal objects. New users, groups and
   permissions stay without access.
2. While the plugin is still installed, look at what will be cleaned up, then
   clean up:

   ```bash
   python manage.py prepare_change_approval_uninstall --dry-run
   python manage.py prepare_change_approval_uninstall
   ```

3. Optional: delete all requests and rules with
   `python manage.py migrate netbox_change_approval zero`.
4. Remove the plugin from `PLUGINS` and `PLUGINS_CONFIG`, restart NetBox and
   its worker, then run `pip uninstall netbox-change-approval`.

Approved changes stay in NetBox. More in
[docs/installation.md](docs/installation.md#uninstalling).

## Documentation

- [Using the plugin](docs/usage.md)
- [Installing, upgrading and uninstalling](docs/installation.md)
- [Settings](docs/configuration.md)
- [E-mail, Teams and webhooks](docs/webhooks.md)
- [REST API and Grafana](docs/api.md)
- [Using it from another plugin](docs/integrating.md)
- [Developer guide](DEVELOPER.md)
- [Changelog](CHANGELOG.md)

## License

Apache License 2.0, see [LICENSE](LICENSE).
