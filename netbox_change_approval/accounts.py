"""
Users, groups and permissions.

They need a few things other objects do not:

- **Validation.** They are plain Django models, so NetBox never sends its
  post_clean signal for them. discovery.wire_up_gated_models() calls
  run_validator_after_full_clean() to run ours after full_clean() instead.
- **Passwords.** A request stores the password's hash, never the password.
  NetBox sets the hash again when it saves the user, with another salt, so that
  second save is recognized here and does not count as another change.
- **Signing in.** Django saves the user at each login (last_login), and people
  change their own password on their account page. Neither needs approval.

Changes from single sign-on, LDAP and remote authentication happen before the
person is signed in, so nobody is behind them and they are not gated.
"""
from functools import wraps

from django.contrib.auth.hashers import check_password, make_password

USER = 'users.user'

#: The typed password, from a form (form_values.py) until validation.
_TYPED_ATTR = '_nbca_typed_password'
#: The password of this instance went through validation.
_CHECKED_ATTR = '_nbca_password_checked'

#: Fields NetBox maintains itself. Never part of a change request.
MAINTAINED_FIELDS = {USER: {'last_login'}}


def is_user(instance):
    return instance._meta.label_lower == USER


def is_maintained(model, field):
    return field.name in MAINTAINED_FIELDS.get(model._meta.label_lower, ())


def note_typed_password(instance, password):
    if password and is_user(instance):
        setattr(instance, _TYPED_ATTR, password)


def _hash_password(instance, request):
    """Put the hash of a newly typed password on the instance."""
    from utilities.api import is_api_request

    if not is_user(instance):
        return
    stored = ''
    if instance.pk is not None:
        stored = type(instance).objects.values_list('password', flat=True).get(pk=instance.pk)
    typed = instance.__dict__.pop(_TYPED_ATTR, None)
    if typed is None and request is not None and is_api_request(request) and instance.password != stored:
        typed = instance.password  # the REST API validates the password as sent
    if not typed:
        return
    instance.password = stored if stored and check_password(typed, stored) else make_password(typed)
    setattr(instance, _CHECKED_ATTR, True)


def password_only(instance, changed, request):
    """
    Whether a plain save changes nothing but a password that needs no
    (further) approval: it was validated a moment ago, the user was created by
    this same save, or it is the person's own.
    """
    if not is_user(instance) or [field.name for field in changed] != ['password']:
        return False
    user = getattr(request, 'user', None)
    return (
        getattr(instance, _CHECKED_ATTR, False)
        or getattr(instance, '_nbca_just_created', False)
        or (user is not None and user.pk == instance.pk)
    )


def same_password(instance):
    """Whether the instance's password is the validated one, even though NetBox
    gave it a new hash since."""
    return is_user(instance) and getattr(instance, _CHECKED_ATTR, False)


def run_validator_after_full_clean(model, validate):
    """Call `validate(instance)` at the end of this model's full_clean()."""
    original = model.full_clean
    if getattr(original, '_nbca_wrapped', False):
        return

    @wraps(original)
    def full_clean(self, *args, **kwargs):
        from netbox.context import current_request

        from .context import applying_change

        original(self, *args, **kwargs)
        if not applying_change.get():
            _hash_password(self, current_request.get())
        validate(self)

    full_clean._nbca_wrapped = True
    model.full_clean = full_clean
