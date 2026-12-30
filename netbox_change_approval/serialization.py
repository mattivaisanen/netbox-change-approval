"""
Generic snapshot/diff/apply helpers that work against any Django model's concrete
fields and many-to-many relations, without per-model code. Deliberately field-level
rather than DRF-serializer-based: by the time our validator sees an instance (inside
NetBoxModel.clean(), called from a ModelForm's _post_clean()), Django has already
assigned every new scalar/FK value onto the in-memory instance and stashed pending
M2M values on `instance._m2m_values` (NetBox's own NetBoxModelForm does this
specifically so custom validators can see them — see CustomValidator._get_instance_attr
in NetBox core). Working at this level means apply() is just "set these attributes
and save", which is the same thing every NetBox ModelForm already does.

Tags (django-taggit's TaggableManager) are listed in local_many_to_many and
NetBox's forms put them in `_m2m_values` like any other many-to-many field, so
they're diffed and applied the same way. Bulk edit's "add tags"/"remove tags"
are folded into `_m2m_values` before validation by bulk.py. Everything that is
a concrete field or a many-to-many field (including custom_field_data, which
is a plain JSONField) is covered.
"""
import json
import re
from datetime import date, datetime, time
from decimal import Decimal
from uuid import UUID

from django.contrib.postgres.fields import ArrayField, RangeField
from django.core.exceptions import FieldDoesNotExist
from django.core.serializers.json import DjangoJSONEncoder
from django.db.backends.postgresql.psycopg_any import Range
from django.db.models.fields.files import FieldFile
from netaddr import IPNetwork

from . import accounts, ports

#: Types ChangeRequest.diff's DjangoJSONEncoder already knows how to serialize
#: (it special-cases these in its .default()) — pass them through as-is so
#: apply-time _coerce()/field.to_python() still gets back a real Decimal/date/
#: datetime/UUID, not a string. Anything NOT one of these, and not already a
#: bare JSON primitive, gets stringified below (see _json_safe) — e.g. an
#: ImageField/FileField attribute is a FieldFile object, not a plain value,
#: and json.dumps() has no idea what to do with one.
_JSON_NATIVE_TYPES = (type(None), str, int, float, bool, dict, list)
_ENCODER_HANDLED_TYPES = (Decimal, date, datetime, time, UUID)


#: Fields holding a password or shared key: NetBox's own, and any field of a
#: plugin named like one. The request keeps the value, because applying it
#: needs it, but pages, the API, webhooks and the change log show SECRET_MASK.
_SECRET_FIELD = re.compile(
    r'(^|_)(password|passwd|passphrase|secret|psk|preshared_key|auth_key|private_key|api_key)$', re.IGNORECASE,
)
SECRET_MASK = '********'


def is_secret(key):
    return bool(_SECRET_FIELD.search(key))


def mask_secret(key, value):
    """`value` as it may be shown: a secret that is set becomes stars."""
    return SECRET_MASK if is_secret(key) and value not in (None, '') else value


def masked_diff(diff):
    """A copy of ChangeRequest.diff with secrets masked, for everything that
    leaves the plugin (API, webhooks, change log)."""
    if not isinstance(diff, dict):
        return diff
    return {
        key: {side: mask_secret(key, v) for side, v in value.items()} if isinstance(value, dict)
        else mask_secret(key, value)
        for key, value in diff.items()
    }


def _json_safe(value):
    if isinstance(value, Range):  # the VLAN ids of a VLAN group
        return {'lower': value.lower, 'upper': value.upper, 'bounds': value.bounds}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, _JSON_NATIVE_TYPES) or isinstance(value, _ENCODER_HANDLED_TYPES):
        return value
    return str(value)


def differs(old, new):
    """Whether two field values differ. netaddr calls 192.0.2.1/24 and
    192.0.2.2/24 equal, because they are in the same network."""
    if isinstance(old, IPNetwork) and isinstance(new, IPNetwork):
        return str(old) != str(new)
    return old != new


def _concrete_fields(model):
    pk_attname = model._meta.pk.attname
    return [
        f for f in model._meta.get_fields()
        if getattr(f, 'concrete', False) and not f.many_to_many and f.attname != pk_attname
        and not getattr(f, 'auto_now', False) and not getattr(f, 'auto_now_add', False)
        # Worked out by the database (NetBox 4.8 has some): never ours to set.
        and not getattr(f, 'generated', False)
        and not accounts.is_maintained(model, f)
    ]


class _ReverseManyToMany:
    """A many-to-many relation seen from the other side (ASN.sites is
    Site.asns). NetBox forms edit some of these directly (the ASN form's
    "Sites"), so they're diffed and applied like the model's own fields."""
    many_to_many = True
    concrete = False

    def __init__(self, rel):
        self.rel = rel
        self.name = rel.get_accessor_name()
        self.related_model = rel.related_model


def _m2m_fields(model):
    fields = list(model._meta.local_many_to_many)
    for rel in model._meta.get_fields():
        if rel.many_to_many and rel.auto_created and not rel.concrete:
            fields.append(_ReverseManyToMany(rel))
    return fields


def _field_map(model):
    mapping = {f.attname: f for f in _concrete_fields(model)}
    mapping.update({f.name: f for f in _m2m_fields(model)})
    return mapping


def _new_m2m_value(instance, field):
    """Return the list of PKs this instance *should* end up with for `field`, or
    None if we have no way to know yet (field untouched by this save)."""
    m2m_values = getattr(instance, '_m2m_values', None)
    if m2m_values and field.name in m2m_values:
        # Objects from a form's multi-select, or plain pks from NetBox's
        # add/remove fields.
        return [getattr(obj, 'pk', obj) for obj in m2m_values[field.name]]
    if instance.pk:
        return list(getattr(instance, field.name).values_list('pk', flat=True))
    return None


def snapshot_create(instance):
    """
    Field dump for a not-yet-saved instance — the audit record of what was
    requested, stored on ChangeRequest.diff. (Create requests don't need a
    reconstruction blueprint: the object is written immediately and tagged
    marked pending rather than queued — see gating.gate()'s docstring —
    so there's nothing to "apply" later beyond removing that tag.) Fields left
    at their model default (field.get_default(), Django's own "nothing was set"
    value — '' or None, matching each field's own empty-value convention) are
    skipped: they're just noise in the approver-facing diff.
    """
    model = type(instance)
    data = {}
    for field in _concrete_fields(model):
        value = getattr(instance, field.attname)
        if value == field.get_default():
            continue
        data[field.attname] = _json_safe(value)
    for field in _m2m_fields(model):
        value = _new_m2m_value(instance, field)
        if value:
            data[field.name] = value
    data.update(_cable_ends(instance))
    if mappings := ports.requested(instance):
        data[ports.PORT_MAPPINGS] = mappings
    return data


def snapshot_delete(instance):
    """
    What a delete removes, for the approver and the record: every field
    that has a value (unlike snapshot_create, values equal to the default
    count too: a cable's "connected" status is worth showing), its
    many-to-many links, and a cable's two ends. Before, a plain cable's
    delete recorded nothing at all, because all its fields were defaults
    and its ends aren't fields.
    """
    model = type(instance)
    data = {}
    for field in _concrete_fields(model):
        value = getattr(instance, field.attname)
        if value is None or value == '' or value == {} or value == []:
            continue
        data[field.attname] = _json_safe(value)
    if instance.pk is not None:
        for field in _m2m_fields(model):
            try:
                value = list(getattr(instance, field.name).values_list('pk', flat=True))
            except Exception:
                continue
            if value:
                data[field.name] = value
        if ports.has_mappings(model) and (mappings := ports.current(instance)):
            data[ports.PORT_MAPPINGS] = mappings
    data.update(_cable_ends(instance))
    return data


def _cable_ends(instance):
    """{'a_terminations': [...], 'b_terminations': [...]} for a cable, as
    ["app_label.model", pk] pairs; {} for anything else."""
    if not _is_cable(type(instance)):
        return {}
    ends = {}
    for key in CABLE_TERMINATION_KEYS:
        try:
            refs = _termination_refs(getattr(instance, key))
        except Exception:
            continue
        if refs:
            ends[key] = refs
    return ends


#: Cable ends aren't model fields (they live in CableTermination rows), so the
#: edit form setting them would give an empty diff and skip approval. They are
#: diffed under these keys as lists of ["app_label.model", pk] pairs instead.
CABLE_TERMINATION_KEYS = ('a_terminations', 'b_terminations')


def _is_cable(model):
    return model._meta.label_lower == 'dcim.cable'


def _termination_refs(objects):
    return sorted([obj._meta.label_lower, obj.pk] for obj in objects)


def _resolve_termination_refs(refs):
    from django.apps import apps

    objects = []
    for label, pk in refs or []:
        model = apps.get_model(label)
        objects.append(model.objects.get(pk=pk))
    return objects


def _cable_terminations_diff(old_instance, new_instance):
    if not getattr(new_instance, '_terminations_modified', False):
        return {}
    diff = {}
    for key in CABLE_TERMINATION_KEYS:
        old_refs = _termination_refs(getattr(old_instance, key))
        new_refs = _termination_refs(getattr(new_instance, key))
        if old_refs != new_refs:
            diff[key] = {'old': old_refs, 'new': new_refs}
    return diff


def _store_upload(value):
    """
    A file or image just uploaded in a form (a device type's front image, a
    plugin's document, ...) is only written to storage when the object is
    saved, and a held edit is never saved. Store it now, under the name the
    field would give it, so the request records a file that exists and
    approving it links the object to that file.
    """
    if isinstance(value, FieldFile) and value and not getattr(value, '_committed', True):
        value.save(value.name, value.file, save=False)


def held_upload_names(model, diff):
    """Names of files stored for a held edit (see _store_upload): the new
    value of each file/image field in an update diff."""
    from django.db.models import FileField

    if model is None or not isinstance(diff, dict):
        return set()
    field_map = _field_map(model)
    names = set()
    for key, change in diff.items():
        field = field_map.get(key)
        if isinstance(field, FileField) and isinstance(change, dict):
            name = change.get('new')
            if isinstance(name, str) and name:
                names.add((field, name))
    return names


def discard_held_uploads(content_type, object_id, diff, keep=()):
    """
    Delete files stored for a held edit that will never be applied (the
    request was rejected, withdrawn or expired, or its submitter replaced
    them with an update). A file the object itself uses now is never
    deleted, nor one named in `keep`.
    """
    model = content_type.model_class()
    held = held_upload_names(model, diff)
    if not held:
        return
    current = model.objects.filter(pk=object_id).first() if object_id is not None else None
    for field, name in held:
        if name in keep:
            continue
        if current is not None and getattr(current, field.attname).name == name:
            continue
        storage = field.storage
        try:
            if storage.exists(name):
                storage.delete(name)
        except Exception:
            import logging
            logging.getLogger('netbox_change_approval').exception('Could not delete held upload %s', name)


def snapshot_update(old_instance, new_instance):
    """{field: {"old": ..., "new": ...}} for fields that actually changed."""
    model = type(new_instance)
    diff = {}
    if _is_cable(model):
        diff.update(_cable_terminations_diff(old_instance, new_instance))
    if ports.has_mappings(model):
        diff.update(ports.diff(old_instance, new_instance))
    for field in _concrete_fields(model):
        if field.name.startswith('_'):
            continue  # NetBox's own cached values (_site, _name, ...)
        old_value = getattr(old_instance, field.attname)
        new_value = getattr(new_instance, field.attname)
        if differs(old_value, new_value):
            _store_upload(new_value)
            diff[field.attname] = {'old': _json_safe(old_value), 'new': _json_safe(new_value)}
    for field in _m2m_fields(model):
        new_value = _new_m2m_value(new_instance, field)
        if new_value is None:
            continue
        old_value = list(getattr(old_instance, field.name).values_list('pk', flat=True))
        if sorted(old_value) != sorted(new_value):
            diff[field.name] = {'old': old_value, 'new': new_value}
    return diff


def _coerce(field, value):
    if value is None:
        return None
    if isinstance(field, ArrayField) and isinstance(value, list):
        return [_coerce(field.base_field, item) for item in value]
    if isinstance(field, RangeField) and isinstance(value, dict):
        return field.to_python(json.dumps(value))
    return field.to_python(value)


def ranges_text(value):
    """A list of stored number ranges as NetBox writes them ("1-99, 200-299"),
    or None if it is something else."""
    if not isinstance(value, list) or not value or not all(
        isinstance(item, dict) and item.keys() == {'lower', 'upper', 'bounds'} for item in value
    ):
        return None
    parts = []
    for item in value:
        first = item['lower'] + (item['bounds'][0] == '(')
        last = item['upper'] - (item['bounds'][1] == ')')
        parts.append(str(first) if first == last else f'{first}-{last}')
    return ', '.join(parts)


def _stored_form(value):
    """
    `value` as it looks after a round-trip through ChangeRequest.diff (a
    JSONField using DjangoJSONEncoder): Decimal/date/UUID become strings, etc.
    Idempotent, so it's safe on a value that has already been round-tripped
    (a diff loaded from the DB) as well as one that hasn't (a diff still in
    memory, e.g. the auto-approval path in gating.gate()).
    """
    return json.loads(json.dumps(_json_safe(value), cls=DjangoJSONEncoder))


def _field_for_key(model, field_map, key):
    try:
        return field_map[key]
    except KeyError:
        raise FieldDoesNotExist(
            f"{model._meta.label} no longer has the field '{key}', so this change cannot be applied."
        )


def find_conflicts(instance, diff):
    """
    Return the diff keys whose *current* value on `instance` no longer matches
    the "old" value recorded when the request was submitted — i.e. fields that
    someone else changed in the meantime. Applying the request as-is would
    silently overwrite those newer edits.
    """
    model = type(instance)
    field_map = _field_map(model)
    conflicts = []
    for key, change in diff.items():
        if key.startswith('_'):
            continue  # cached values, in requests from before 0.7.4
        old = change.get('old')
        if _is_cable(model) and key in CABLE_TERMINATION_KEYS:
            if _termination_refs(getattr(instance, key)) != sorted(old or []):
                conflicts.append(key)
            continue
        if key == ports.PORT_MAPPINGS and ports.has_mappings(model):
            if ports.conflicts(instance, change):
                conflicts.append(key)
            continue
        field = _field_for_key(model, field_map, key)
        if field.many_to_many:
            current = list(getattr(instance, field.name).values_list('pk', flat=True))
            if sorted(_stored_form(current)) != sorted(_stored_form(old or [])):
                conflicts.append(key)
        elif _stored_form(getattr(instance, field.attname)) != _stored_form(old):
            conflicts.append(key)
    return conflicts


def conflicts_for(content_type, object_id, diff):
    """Read-only variant for display (the change request detail page). Returns
    (conflicting field keys, object_missing)."""
    model = content_type.model_class()
    try:
        instance = model.objects.get(pk=object_id)
    except model.DoesNotExist:
        return [], True
    try:
        return find_conflicts(instance, diff), False
    except FieldDoesNotExist:
        return [], False  # surfaced as its own error at apply time


def apply_update(content_type, object_id, diff):
    """
    Apply an approved UPDATE. Refuses (raises ChangeConflict, writes nothing) if
    any field in the diff changed after the request was submitted, so an
    approval can never overwrite a newer edit to the same object.

    Must run inside a transaction (ChangeRequest.apply() opens one): the row is
    locked with SELECT ... FOR UPDATE so nothing can change it between the
    conflict check and the save.
    """
    from .exceptions import ChangeConflict

    model = content_type.model_class()
    try:
        instance = model.objects.select_for_update().get(pk=object_id)
    except model.DoesNotExist:
        raise ChangeConflict(f'{model._meta.verbose_name} #{object_id}', [], missing=True)
    field_map = _field_map(model)

    conflicts = find_conflicts(instance, diff)
    if conflicts:
        raise ChangeConflict(str(instance), conflicts)

    m2m_updates = {}
    for key, change in diff.items():
        if _is_cable(model) and key in CABLE_TERMINATION_KEYS:
            setattr(instance, key, _resolve_termination_refs(change['new']))
            continue
        if key == ports.PORT_MAPPINGS and ports.has_mappings(model):
            continue  # saved below, after the port itself
        field = _field_for_key(model, field_map, key)
        if field.many_to_many:
            m2m_updates[field.name] = change['new']
        else:
            setattr(instance, field.attname, _coerce(field, change['new']))

    instance.full_clean()
    instance.save()
    for name, ids in m2m_updates.items():
        # Objects, not pks: tags (django-taggit) only accept Tag objects or names.
        related_model = field_map[name].related_model
        getattr(instance, name).set(list(related_model.objects.filter(pk__in=ids)))
    if ports.PORT_MAPPINGS in diff and ports.has_mappings(model):
        ports.save(instance, diff[ports.PORT_MAPPINGS]['new'])
    return instance


def apply_delete(content_type, object_id):
    from .exceptions import ChangeConflict

    model = content_type.model_class()
    try:
        instance = model.objects.get(pk=object_id)
    except model.DoesNotExist:
        raise ChangeConflict(f'{model._meta.verbose_name} #{object_id}', [], missing=True)
    instance.delete()
