"""
Plugin settings superusers can change in NetBox (Change Approval → Settings).

configuration.py (PLUGINS_CONFIG['netbox_change_approval']) gives every
setting its value, as before. A value saved on the settings page overrides it
until someone presses "Use configuration.py" next to it. Saving a value equal
to the configuration.py value removes the override, so the two stay in sync:
the page only stores what differs.

Saved values are PluginSetting rows, read when a setting is used (at most once
per web request), never cached at startup. A change therefore applies at once
in every NetBox process and in the background worker, without a restart.

`exempt_models` is not editable here: it is the emergency off switch, read
when NetBox starts to decide which models are wired up at all. It must work
even when this plugin, its database table or its pages are what's broken, and
a value saved in the database must never be able to override it. The page
shows it read-only.

Changing a setting doesn't need approval: PluginSetting is one of this
plugin's own models, which are never gated (discovery.py).
"""
from dataclasses import dataclass, field

from django.core.checks import Warning, register
from django.db import connection
from django.utils.translation import gettext_lazy as _

APP = 'netbox_change_approval'

#: Attribute on the current request that holds this request's saved values.
_MEMO_ATTR = '_change_approval_settings'

KIND_GROUP = 'group'
KIND_DAYS = 'days'
KIND_NUMBER = 'number'
KIND_CHOICE = 'choice'
KIND_BOOL = 'bool'
KIND_TEMPLATE = 'template'


@dataclass(frozen=True)
class Setting:
    key: str
    label: str
    help_text: str
    kind: str
    choices: tuple = field(default=())

    def normalize(self, value):
        """The value as this plugin uses it, so equal meanings compare equal
        (e.g. 0 and None both mean "never expire")."""
        if self.kind == KIND_BOOL:
            return value is not False
        if self.kind in (KIND_DAYS, KIND_NUMBER):
            try:
                return int(value) if value else None
            except (TypeError, ValueError):
                return None
        if self.kind == KIND_CHOICE:
            keys = [key for key, _label in self.choices]
            return value if value in keys else keys[0]
        if self.kind == KIND_TEMPLATE:
            from .message_template import DEFAULT, clean
            return clean(value).strip() or DEFAULT
        return value or None


SETTINGS = (
    Setting(
        'pending_row_style',
        _('Pending row style'),
        _('How pending objects look in object lists and rack elevations.'),
        KIND_CHOICE,
        choices=(
            ('by_action', _('By action: green new, blue edit, red delete, with the requested values')),
            ('outline', _('Outline: one yellow outline for every pending object')),
        ),
    ),
    Setting(
        'group_components_with_parent',
        _('Group components with their new device or VM'),
        _(
            'Interfaces, ports, IPs and other components of a device or VM waiting for approval '
            'belong to its request instead of getting their own.'
        ),
        KIND_BOOL,
    ),
    Setting(
        'work_sheets',
        _('Field work sheet'),
        _('Turn approved changes that need work on site into tasks on the Work Sheet.'),
        KIND_BOOL,
    ),
    Setting(
        'change_sets',
        _('Change sets'),
        _('Let people collect several changes in a change set and submit them for approval as one.'),
        KIND_BOOL,
    ),
    Setting(
        'scheduled_approvals',
        _('Scheduled approvals'),
        _(
            'Approvers can give a time to apply an approved change, such as a maintenance window. '
            'Off: changes apply when approved; ones already scheduled still apply at their time.'
        ),
        KIND_BOOL,
    ),
    Setting(
        'send_back',
        _('Send back'),
        _(
            'Approvers can send a request back to its submitter for changes instead of rejecting it. '
            'Off: requests already sent back can still be revised.'
        ),
        KIND_BOOL,
    ),
    Setting(
        'comments',
        _('Comments'),
        _('Anyone who can see a request can comment on it. Off: earlier comments stay visible.'),
        KIND_BOOL,
    ),
    Setting(
        'stand_ins',
        _('Stand-ins'),
        _(
            'Approvers who are away can name a stand-in on the Away page, who decides for them. '
            'Off: the page is closed and approvals go to the group members only.'
        ),
        KIND_BOOL,
    ),
    Setting(
        'notifications',
        _('Notifications'),
        _('NetBox notifications (the bell) about change requests. Off: none; Event Rules still run.'),
        KIND_BOOL,
    ),
    Setting(
        'widget_drawings',
        _('Widget drawings'),
        _('The animated drawing in the Pending Approvals widget when nothing is waiting.'),
        KIND_BOOL,
    ),
    Setting(
        'status_changes',
        _('Status changes without approval'),
        _(
            'Edits that change only the status of an object (planned to active and so on) apply at once, unless '
            'a "Needs approval" rule other than the Default rule covers the object. '
            'Off: they need approval like any other edit.'
        ),
        KIND_BOOL,
    ),
    Setting(
        'background_threshold',
        _('Background jobs'),
        _(
            'Approving or rejecting at least this many changes at once runs as a NetBox background job, '
            'so a big decision cannot time out. 1: always. Empty: never.'
        ),
        KIND_NUMBER,
    ),
    Setting(
        'webhook_message',
        _('Webhook message'),
        _(
            'The text webhooks get as {{ data.message }}, in Jinja2. Variables: by, by_email, title, action, '
            'object_type, object, comment, link, id, status, reason, submitted_by, submitted_by_email, '
            'approver_group. Teams needs a blank line between lines. Empty: the default text.'
        ),
        KIND_TEMPLATE,
    ),
)

BY_KEY = {setting.key: setting for setting in SETTINGS}

#: Only configuration.py sets these (see module docstring).
CONFIG_ONLY = ('exempt_models',)

#: Whether the PluginSetting table exists in this process's database yet. Code
#: can run before `migrate` (e.g. during the migration that creates it).
_table_ready = False


def config_value(key, default=None):
    """The configuration.py value (or the plugin default)."""
    from netbox.plugins.utils import get_plugin_config

    return get_plugin_config(APP, key, default)


def plugin_default(key):
    from . import config

    return config.default_settings.get(key)


def _load():
    global _table_ready
    from .models import PluginSetting

    if not _table_ready:
        if PluginSetting._meta.db_table not in connection.introspection.table_names():
            return {}
        _table_ready = True
    return {
        key: value
        for key, value in PluginSetting.objects.filter(key__in=BY_KEY).values_list('key', 'value')
    }


def saved_values():
    """{key: saved value} for every setting saved on the settings page.
    Read from the database once per request (every use outside a request)."""
    from netbox.context import current_request

    request = current_request.get()
    memo = getattr(request, _MEMO_ATTR, None) if request is not None else None
    if memo is not None:
        return memo
    values = _load()
    if request is not None:
        try:
            setattr(request, _MEMO_ATTR, values)
        except AttributeError:
            pass
    return values


def forget_request_values():
    from netbox.context import current_request

    request = current_request.get()
    if request is not None and hasattr(request, _MEMO_ATTR):
        delattr(request, _MEMO_ATTR)


def get_setting(key, default=None):
    """The value in effect: saved on the settings page, else configuration.py,
    else the plugin default. Use this instead of get_plugin_config()."""
    if key in BY_KEY:
        saved = saved_values()
        if key in saved:
            return saved[key]
    return config_value(key, default)


def source(key):
    """Where the value in effect comes from: 'saved', 'config' or 'default'."""
    if key in BY_KEY and key in saved_values():
        return 'saved'
    if key in BY_KEY:
        setting = BY_KEY[key]
        if setting.normalize(config_value(key)) == setting.normalize(plugin_default(key)):
            return 'default'
    elif config_value(key) == plugin_default(key):
        return 'default'
    return 'config'


def save(key, value, user=None):
    """Store `value` for `key`, or drop the saved value when it means the same
    as configuration.py's. Returns True if a value is now saved."""
    from .models import PluginSetting

    setting = BY_KEY[key]
    if setting.normalize(value) == setting.normalize(config_value(key)):
        reset(key)
        return False
    previous = saved_values().get(key, object())
    PluginSetting.objects.update_or_create(key=key, defaults={'value': value, 'updated_by': user})
    forget_request_values()
    if previous != value:
        _after_change(key)
    return True


def reset(key):
    """Go back to the configuration.py value."""
    from .models import PluginSetting

    deleted, _rows = PluginSetting.objects.filter(key=key).delete()
    forget_request_values()
    if deleted:
        _after_change(key)
    return bool(deleted)


def _after_change(key):
    """Hook for settings that need more than a fresh read when they change."""


def _is_whole_number(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


@register()
def check_settings(app_configs, **kwargs):
    """
    Warns about wrong values in configuration.py. Runs with manage.py commands
    such as migrate, without database queries. The plugin itself falls back to
    a safe value when it reads a wrong one.
    """
    from django.apps import apps

    from . import config, message_template

    problems = []

    def warn(key, text):
        problems.append(Warning(f'{key} {text}', id=f'{APP}.{key}'))

    defaults = config.default_settings
    for key in defaults:
        value = config_value(key)
        if isinstance(defaults[key], bool):
            if not isinstance(value, bool):
                warn(key, 'must be True or False.')
        elif key in ('background_threshold', 'expire_pending_after_days'):
            if value is not None and not _is_whole_number(value):
                warn(key, 'must be a whole number or None.')
        elif key == 'exempt_models':
            if not isinstance(value, (list, tuple, set)):
                warn(key, "must be a list such as ['dcim.cable'].")
                continue
            for label in value:
                try:
                    apps.get_model(label)
                except (LookupError, ValueError, AttributeError):
                    warn(key, f'has {label!r}, which is not an object type in this NetBox.')
        elif key == 'pending_row_style':
            styles = [style for style, _label in BY_KEY[key].choices]
            if value not in styles:
                warn(key, f'must be one of: {", ".join(styles)}.')
        elif not isinstance(value, str) and value is not None:
            warn(key, 'must be text.')
        elif key == 'webhook_message':
            try:
                message_template.check(value)
            except ValueError as error:
                warn(key, f'has an error: {error}')
    return problems
