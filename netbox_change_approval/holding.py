"""
New objects that would do something on their own are switched off until they
are approved.

A new object exists as soon as it is submitted (see DEVELOPER.md "Create is
different"). For most objects that only means it can be seen. A new user, group
or permission would give access at once, and a new event rule would start
sending, before anyone approved it. So while such a request is pending:

- users, permissions, event rules, custom links and config contexts are saved
  as inactive (SWITCHES);
- groups are saved without members and permissions (MEMBERSHIPS).

The request records what was asked for, and release() applies it on approval.
Rejecting deletes the object, as for any other new object.
"""
from django.db.models.signals import m2m_changed, pre_save

from netbox.context import current_request

from .context import applying_change
from .discovery import is_gated_model, model_label
from .models import ActionChoices, ChangeRequest, StatusChoices

#: {model label: the field that turns it on}
SWITCHES = {
    'users.user': 'is_active',
    'users.objectpermission': 'enabled',
    'extras.configcontext': 'is_active',
    'extras.customlink': 'enabled',
    'extras.eventrule': 'enabled',
}
#: {model label: its many-to-many fields that give access}
MEMBERSHIPS = {
    'users.group': ('users', 'object_permissions'),
}


def held_fields(model):
    label = model_label(model)
    if label in SWITCHES:
        return (SWITCHES[label],)
    return MEMBERSHIPS.get(label, ())


def record(instance, diff):
    """Make sure the diff of a create says what was asked for in every held
    field: values equal to the model's default are normally left out."""
    switch = SWITCHES.get(model_label(type(instance)))
    if switch is not None:
        diff[switch] = getattr(instance, switch)


def _pending_create(instance, request):
    """The pending request creating `instance`, if this save comes from the
    person who submitted it. People who may skip approval are not held back."""
    from .gating import peek_pending_create

    if instance.pk is None:
        change_request = peek_pending_create(instance, request)
        waiting = change_request is not None and change_request.status == StatusChoices.PENDING
        return change_request if waiting else None
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated:
        return None
    from core.models import ObjectType

    return ChangeRequest.objects.filter(
        content_type=ObjectType.objects.get_for_model(instance), object_id=instance.pk,
        status=StatusChoices.PENDING, action=ActionChoices.CREATE, submitted_by=user,
    ).first()


def hold_switch(sender, instance, raw=False, **kwargs):
    switch = SWITCHES[model_label(sender)]
    if raw or applying_change.get() or not getattr(instance, switch):
        return
    if _pending_create(instance, current_request.get()) is not None:
        setattr(instance, switch, False)


def hold_memberships(sender, instance, action, reverse, model, pk_set, **kwargs):
    """Django adds exactly the ids left in `pk_set` after this signal."""
    if action != 'pre_add' or applying_change.get() or model_label(type(instance)) not in MEMBERSHIPS:
        return
    if _pending_create(instance, current_request.get()) is not None:
        pk_set.clear()


def release(change_request):
    """Give an approved new object what its request asked for. Runs inside
    ChangeRequest.apply()."""
    model = change_request.content_type.model_class()
    fields = held_fields(model) if model is not None else ()
    if not fields or not is_gated_model(model):
        return
    diff = change_request.diff
    instance = model.objects.select_for_update().get(pk=change_request.object_id)
    switch = SWITCHES.get(model_label(model))
    if switch is not None:
        if diff.get(switch) and not getattr(instance, switch):
            if hasattr(instance, 'snapshot'):
                instance.snapshot()
            setattr(instance, switch, True)
            instance.save()
        return
    for name in fields:
        if diff.get(name):
            manager = getattr(instance, name)
            manager.add(*manager.model.objects.filter(pk__in=diff[name]))


def connect():
    from django.apps import apps

    for label in SWITCHES:
        model = apps.get_model(label)
        if is_gated_model(model):
            pre_save.connect(hold_switch, sender=model, dispatch_uid=f'netbox_change_approval:{label}:hold')
    for label, names in MEMBERSHIPS.items():
        model = apps.get_model(label)
        if not is_gated_model(model):
            continue
        for name in names:
            through = getattr(model, name).through
            m2m_changed.connect(
                hold_memberships, sender=through, dispatch_uid=f'netbox_change_approval:{label}:{name}:hold',
            )
