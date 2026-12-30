"""
Finds every NetBox object type this plugin should gate, and runs our validator
on create/update of those types (from NetBox's post_clean signal, next to
CUSTOM_VALIDATORS). Delete gating (netbox_change_approval.signals) and the detail-page
banner (netbox_change_approval.template_content) both source their model list from
here too, so there is exactly one place that decides "is this model gated".
"""
from django.apps import apps

from netbox.models import AdminModel, ChangeLoggedModel, NetBoxModel

#: dotted path of the validator every gated model runs on create/update
VALIDATOR_PATH = 'netbox_change_approval.validators.ApprovalGateValidator'

#: this plugin's own app label — its own models are never gated (an approval rule
#: does not itself require approval; that way lies infinite regress)
OWN_APP_LABEL = 'netbox_change_approval'

#: NetBox's own apps. Here, objects on NetBox's smaller base classes need
#: approval too (tags, assignments, component templates, owners, ...). Other
#: plugins often use those classes for logs and helper rows, so for plugins
#: only full NetBox objects count.
CORE_APPS = {
    'circuits', 'core', 'dcim', 'extras', 'ipam', 'tenancy', 'users', 'virtualization', 'vpn', 'wireless',
}

#: Plain Django models in NetBox that decide who may do what (accounts.py).
ACCOUNT_MODELS = {'users.group', 'users.objectpermission', 'users.user'}

#: Core objects on those smaller base classes that do not need approval.
NOT_GATED = {
    'dcim.cabletermination',  # part of its cable's change
    'extras.journalentry',    # a person's own notes
    'extras.savedfilter',     # personal, unless shared
    'extras.tableconfig',     # personal, unless shared
}


def _exempt_labels():
    """The `exempt_models` setting in lower case. Wrong entries are ignored, so
    they never turn approval off (plugin_settings.check_settings reports them)."""
    from netbox.plugins.utils import get_plugin_config

    labels = get_plugin_config(OWN_APP_LABEL, 'exempt_models', None)
    if not isinstance(labels, (list, tuple, set)):
        return set()
    return {label.lower() for label in labels if isinstance(label, str)}


def _covers(model):
    """Whether this is a type of object that needs approval, settings aside."""
    if model._meta.app_label == OWN_APP_LABEL or model._meta.abstract or model._meta.proxy:
        return False
    if issubclass(model, NetBoxModel):
        return True
    label = model_label(model)
    if label in ACCOUNT_MODELS:
        return True
    return (
        model._meta.app_label in CORE_APPS
        and issubclass(model, (ChangeLoggedModel, AdminModel))
        and label not in NOT_GATED
    )


def iter_gated_models():
    """
    Yield every concrete model class this plugin should gate (see _covers),
    except what the 'exempt_models' plugin setting lists (as
    'app_label.model_name' strings).
    """
    exempt = _exempt_labels()
    for model in apps.get_models():
        if _covers(model) and model_label(model) not in exempt:
            yield model


def model_label(model):
    return f'{model._meta.app_label}.{model._meta.model_name}'


def is_gated_model(model):
    """Cheap single-model check (no apps.get_models() scan) — same rules as
    iter_gated_models(), used by middleware.py on every add-view request."""
    return _covers(model) and model_label(model) not in _exempt_labels()


def wire_up_gated_models():
    """
    Run this plugin's validator on create/update of every gated model.

    NetBox runs CUSTOM_VALIDATORS from a post_clean receiver
    (extras.signals.run_save_validators), reading them through get_config():
    from configuration.py if set there, else from the active Configuration
    Revision. This connects a second post_clean receiver per gated model
    instead of adding to settings.CUSTOM_VALIDATORS: a value written to
    settings would hide the Configuration Revision value and lock that field
    in NetBox's form. NetBox's receiver is connected first, so the operator's
    own validators still run before ours, as when ours was appended to them.
    """
    from netbox.signals import post_clean

    from .accounts import run_validator_after_full_clean

    for model in iter_gated_models():
        if model_label(model) in ACCOUNT_MODELS:  # these send no post_clean
            run_validator_after_full_clean(model, lambda instance: run_approval_validator(type(instance), instance))
            continue
        post_clean.connect(
            run_approval_validator, sender=model,
            dispatch_uid=f'netbox_change_approval:{model._meta.label}:validate',
        )


def run_approval_validator(sender, instance, **kwargs):
    from .form_values import FORM_ERRORS_ATTR

    if getattr(instance, FORM_ERRORS_ATTR, False):
        return  # the form is shown again and nothing is saved

    # NetBox's own runner: same request lookup and validator call as for
    # CUSTOM_VALIDATORS.
    from extras.utils import run_validators

    run_validators(instance, [VALIDATOR_PATH])
