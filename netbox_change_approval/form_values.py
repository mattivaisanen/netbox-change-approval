"""
Show the validator what a form will save after the object itself.

NetBox's main form class (NetBoxModelForm) puts a form's many-to-many values in
`instance._m2m_values` before validating, so a validator can see them. Many of
NetBox's other forms (users, groups, permissions, tags, custom fields, config
contexts, ...) are plain Django forms that do not. Without this module, adding
someone to a group on the group's page would look like "nothing changed".

Django's ModelForm._post_clean() is wrapped to add those values, for objects
that need approval only. It also:

- hands the typed password of a user form to accounts.py, because NetBox sets
  it after validation;
- hands over a front port's rear ports, which are rows of their own (ports.py);
- skips the approval check while the form has errors. The form is shown again
  and nothing is saved, so there must be no change request either.
"""
from functools import wraps

from django.forms.models import BaseModelForm

from .discovery import is_gated_model

#: Set on an instance while a form with errors validates it.
FORM_ERRORS_ATTR = '_nbca_form_has_errors'


def _many_to_many_names(model):
    names = [field.name for field in model._meta.local_many_to_many]
    names += [
        rel.get_accessor_name() for rel in model._meta.get_fields()
        if rel.many_to_many and rel.auto_created and not rel.concrete
    ]
    return names


def _collect(form):
    from netbox.forms import NetBoxModelForm

    from . import accounts, ports

    instance = form.instance
    if not isinstance(form, NetBoxModelForm):
        instance._m2m_values = {
            name: list(form.cleaned_data[name] or ())
            for name in _many_to_many_names(type(instance)) if name in form.cleaned_data
        }
    accounts.note_typed_password(instance, form.cleaned_data.get('password'))
    ports.note_form_value(instance, form.cleaned_data)


def _wrap_post_clean(original):
    @wraps(original)
    def _post_clean(self):
        if not is_gated_model(type(self.instance)):
            return original(self)
        if not self._errors:
            _collect(self)
            return original(self)
        instance = self.instance
        setattr(instance, FORM_ERRORS_ATTR, True)
        try:
            return original(self)
        finally:
            delattr(instance, FORM_ERRORS_ATTR)

    _post_clean._nbca_wrapped = True
    return _post_clean


def patch_model_forms():
    if not getattr(BaseModelForm._post_clean, '_nbca_wrapped', False):
        BaseModelForm._post_clean = _wrap_post_clean(BaseModelForm._post_clean)
