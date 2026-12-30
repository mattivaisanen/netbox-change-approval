"""
The rear ports of a front port, and the other way round.

Which positions are connected is stored in rows of their own (PortMapping,
PortTemplateMapping), written after the port is saved. Like the ends of a
cable, they are part of the port's change, under the key PORT_MAPPINGS: a
sorted list of [position, id of the other port, position on the other port].
"""
from django.apps import apps

PORT_MAPPINGS = 'connected_ports'

#: {port model: (model of the rows, this port's field, the other port's field)}
_MODELS = {
    'dcim.frontport': ('dcim.PortMapping', 'front_port', 'rear_port'),
    'dcim.rearport': ('dcim.PortMapping', 'rear_port', 'front_port'),
    'dcim.frontporttemplate': ('dcim.PortTemplateMapping', 'front_port', 'rear_port'),
    'dcim.rearporttemplate': ('dcim.PortTemplateMapping', 'rear_port', 'front_port'),
}
_FORM_VALUE_ATTR = '_nbca_port_mappings'


def has_mappings(model):
    return model._meta.label_lower in _MODELS


def _setup(model):
    row_model, own, other = _MODELS[model._meta.label_lower]
    return apps.get_model(row_model), own, other


def other_port_model(model):
    row_model, _own, other = _setup(model)
    return row_model._meta.get_field(other).related_model


def note_form_value(instance, cleaned_data):
    """Front port forms list "<rear port id>:<position>", in the order of the
    front port's own positions."""
    if not has_mappings(type(instance)) or 'rear_ports' not in cleaned_data:
        return
    pairs = [value.split(':') for value in cleaned_data['rear_ports'] or ()]
    setattr(instance, _FORM_VALUE_ATTR, [
        [position, int(pk), int(other_position)] for position, (pk, other_position) in enumerate(pairs, start=1)
    ])


def requested(instance):
    """The mappings this save asks for, or None if it does not touch them."""
    if not has_mappings(type(instance)):
        return None
    value = getattr(instance, _FORM_VALUE_ATTR, None)
    if value is not None:
        return sorted(value)
    # The REST API: rows as dictionaries.
    rows = (getattr(instance, '_m2m_values', None) or {}).get('mappings')
    if rows is None:
        return None
    _row_model, own, other = _setup(type(instance))
    return sorted([row[f'{own}_position'], row[other].pk, row[f'{other}_position']] for row in rows)


def current(instance):
    row_model, own, other = _setup(type(instance))
    return sorted(
        list(row) for row in row_model.objects.filter(**{own: instance.pk})
        .values_list(f'{own}_position', f'{other}_id', f'{other}_position')
    )


def diff(old_instance, new_instance):
    new = requested(new_instance)
    if new is None:
        return {}
    old = current(old_instance)
    return {} if old == new else {PORT_MAPPINGS: {'old': old, 'new': new}}


def conflicts(instance, change):
    """Whether the mappings changed since the request, or another port took
    one of the requested positions."""
    if current(instance) != sorted(change.get('old') or []):
        return True
    row_model, own, other = _setup(type(instance))
    taken = set(
        row_model.objects.filter(**{f'{other}__in': [pk for _p, pk, _o in change.get('new') or []]})
        .exclude(**{own: instance.pk}).values_list(f'{other}_id', f'{other}_position')
    )
    return any((pk, position) in taken for _p, pk, position in change.get('new') or [])


def save(instance, value):
    from dcim.utils import reconcile_port_mappings

    row_model, own, other = _setup(type(instance))
    reconcile_port_mappings(row_model, parent_field=own, parent=instance, desired=[
        {f'{own}_position': position, f'{other}_id': pk, f'{other}_position': other_position}
        for position, pk, other_position in value or []
    ])


def names(model, value):
    """The mappings as text: ["1: Rear 1 (2)", ...]."""
    other_model = other_port_model(model)
    found = {obj.pk: str(obj) for obj in other_model.objects.filter(pk__in=[row[1] for row in value])}
    return [
        f'{position}: {found.get(pk, f"#{pk} (not found)")} ({other_position})'
        for position, pk, other_position in value
    ]
