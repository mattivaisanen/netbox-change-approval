"""
A change request's changes as rows for people: field labels, related objects by
name and what a revision changed. Used by the pages, notifications and the API.
"""
from django.core.exceptions import FieldDoesNotExist
from django.utils.translation import gettext as _

from . import ports, serialization
from .models import ActionChoices


def _relation_for_key(model, key):
    field_name = key[:-3] if key.endswith('_id') else key
    try:
        field = model._meta.get_field(field_name)
    except FieldDoesNotExist:
        return None
    if not field.is_relation or field.related_model is None:
        return None
    return field


def prefetch_display_names(change_requests):
    """
    {(related model, pk): str} for every related object named in these
    requests' diffs, fetched with one query per related model. _diff_rows()
    uses it instead of one query per field per request (the inbox and the
    dashboard widget show many requests at once).
    """
    wanted = {}
    for change_request in change_requests:
        diff = change_request.diff
        model = change_request.content_type.model_class()
        if model is None or not isinstance(diff, dict):
            continue
        for key, value in diff.items():
            field = _relation_for_key(model, key)
            if field is None:
                continue
            values = (
                [value.get('old'), value.get('new')]
                if change_request.action == ActionChoices.UPDATE and isinstance(value, dict) else [value]
            )
            pks = wanted.setdefault(field.related_model, set())
            for item in values:
                for pk in (item if isinstance(item, (list, tuple)) else [item]):
                    if isinstance(pk, (int, str)) and not isinstance(pk, bool):
                        pks.add(pk)
    names = {}
    for related_model, pks in wanted.items():
        try:
            for obj in related_model.objects.filter(pk__in=pks):
                names[(related_model, obj.pk)] = str(obj)
        except (ValueError, TypeError):
            continue
    return names


def _resolve_display(model, key, value, names=None):
    """
    Diff values are stored as raw PKs for FK/M2M fields (that's what apply()
    needs to reconstruct the object) — but a bare integer tells an approver
    nothing about *which* site, rack, location, etc. is involved. Resolve to the
    related object's own string representation for display wherever possible.
    """
    if value is None:
        return value
    if serialization.is_secret(key):
        return serialization.mask_secret(key, value)
    if (text := serialization.ranges_text(value)) is not None:
        return text
    if key in serialization.CABLE_TERMINATION_KEYS and isinstance(value, (list, tuple)):
        return _termination_names(value)
    if key == ports.PORT_MAPPINGS and ports.has_mappings(model) and isinstance(value, (list, tuple)):
        return ports.names(model, value)

    field_name = key[:-3] if key.endswith('_id') else key
    try:
        field = model._meta.get_field(field_name)
    except FieldDoesNotExist:
        return value

    if not field.is_relation or field.related_model is None:
        return value

    related_model = field.related_model
    if names is not None:
        if field.many_to_many:
            if not isinstance(value, (list, tuple)):
                return value
            return [names.get((related_model, pk), f'#{pk} (not found)') for pk in value]
        if (related_model, value) in names:
            return names[(related_model, value)]
    if field.many_to_many:
        if not isinstance(value, (list, tuple)):
            return value
        found = {obj.pk: str(obj) for obj in related_model.objects.filter(pk__in=value)}
        return [found.get(pk, f'#{pk} (not found)') for pk in value]

    try:
        return str(related_model.objects.get(pk=value))
    except related_model.DoesNotExist:
        return f'#{value} (not found)'


def _termination_names(refs):
    """A cable end stored as [["dcim.interface", 12], ...] -> "sw1 eth1, sw1 eth2"."""
    from django.apps import apps

    names = []
    for ref in refs:
        try:
            label, pk = ref
            obj = apps.get_model(label).objects.filter(pk=pk).first()
        except (LookupError, TypeError, ValueError):
            names.append(str(ref))
            continue
        if obj is None:
            names.append(f'#{pk} (not found)')
            continue
        parent = getattr(obj, 'parent_object', None)
        names.append(f'{parent} {obj}' if parent is not None else str(obj))
    return ', '.join(names)


_CABLE_END_LABELS = {'a_terminations': _('A side'), 'b_terminations': _('B side')}


def _field_label(model, key):
    """Diff keys are attnames (e.g. 'device_id', 'u_height') — the raw storage
    name, not something an approver should have to decode. Resolve to the
    field's own verbose_name, same label NetBox's own forms show."""
    if key in _CABLE_END_LABELS:
        return str(_CABLE_END_LABELS[key])
    if key == ports.PORT_MAPPINGS and ports.has_mappings(model):
        return str(ports.other_port_model(model)._meta.verbose_name_plural)
    field_name = key[:-3] if key.endswith('_id') else key
    try:
        field = model._meta.get_field(field_name)
    except FieldDoesNotExist:
        return key
    if not hasattr(field, 'verbose_name'):  # seen from the other side: a group's users
        return str(field.related_model._meta.verbose_name_plural)
    return str(field.verbose_name)


def _tidy(value):
    """Show whole numbers stored as decimals (rack position 10.0) as 10."""
    from decimal import Decimal

    if isinstance(value, bool):
        return value
    if isinstance(value, (Decimal, float)) and value == int(value):
        return int(value)
    if isinstance(value, str):
        try:
            number = Decimal(value)
        except Exception:
            return value
        if number == number.to_integral_value() and '.' in value and value.replace('.', '', 1).lstrip('-').isdigit():
            return str(int(number))
    return value


def _diff_rows(change_request, conflict_fields=(), names=None):
    rows = _raw_diff_rows(change_request, conflict_fields, names)
    for row in rows:
        row['old'] = _tidy(row['old'])
        row['new'] = _tidy(row['new'])
    return rows


def _raw_diff_rows(change_request, conflict_fields=(), names=None):
    diff = change_request.diff
    if not isinstance(diff, dict):
        return []
    model = change_request.content_type.model_class()

    if change_request.action == ActionChoices.UPDATE:
        return [
            {
                'field': field,
                'label': _field_label(model, field),
                'old': _resolve_display(model, field, change.get('old'), names),
                'new': _resolve_display(model, field, change.get('new'), names),
                'conflict': field in conflict_fields,
            }
            for field, change in sorted(diff.items())
        ]
    if change_request.action == ActionChoices.CREATE:
        return [
            {
                'field': field,
                'label': _field_label(model, field),
                'old': None,
                'new': _resolve_display(model, field, value, names),
            }
            for field, value in sorted(diff.items())
        ]
    # delete: diff is a full snapshot of what's being removed
    return [
        {
            'field': field,
            'label': _field_label(model, field),
            'old': _resolve_display(model, field, value, names),
            'new': _('(deleted)'),
        }
        for field, value in sorted(diff.items())
    ]


def mark_revision_changes(change_request, rows, names=None):
    """
    Mark the rows of a revised request whose value changed since the
    previous revision: row['revised'] is set and row['was'] holds what the
    previous revision proposed, shown struck through before the value.
    A field the previous revision had and this one dropped gets a row too.
    Returns the rows, sorted by field like _diff_rows().
    """
    import copy

    if change_request.revision <= 1 or not isinstance(change_request.previous_diff, dict):
        return rows
    previous = copy.copy(change_request)
    previous.diff = change_request.previous_diff
    try:
        before = {row['field']: row for row in _diff_rows(previous, names=names)}
    except Exception:
        return rows
    action = change_request.action
    side = 'old' if action == ActionChoices.DELETE else 'new'
    now = {row['field']: row for row in rows}
    for field, row in before.items():
        if field in now:
            continue
        if action == ActionChoices.UPDATE:
            # Not in this revision: the field stays as it is now.
            now[field] = {**row, 'new': row['old'], 'conflict': False}
        else:
            now[field] = {**row, 'old': None, 'new': None if action == ActionChoices.CREATE else row['new']}
    for field, row in now.items():
        if field in before:
            was = before[field][side]
        else:
            was = row['old'] if action == ActionChoices.UPDATE else None
        # Two different secrets look the same once masked: compare the values.
        secret_changed = serialization.is_secret(field) and previous.diff.get(field) != change_request.diff.get(field)
        if was != row[side] or secret_changed:
            row['revised'] = True
            row['was'] = was
    return [now[field] for field in sorted(now)]
