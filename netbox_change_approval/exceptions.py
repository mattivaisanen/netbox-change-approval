from django.utils.translation import gettext as _


class ObjectLocked(Exception):
    """Raised when an object already has a pending ChangeRequest against it."""
    def __init__(self, change_request, message=None):
        self.change_request = change_request
        super().__init__(message or (
            _(
                'This object already has a change waiting for approval (request #%(pk)s). That request must '
                'be decided or withdrawn before you can make another change.'
            ) % {'pk': change_request.pk}
        ))


class ChangeConflict(Exception):
    """
    Raised when applying an approved UPDATE would overwrite something that
    changed after the request was submitted (via the API, a script, a bypass
    user, ...), or when the target object no longer exists. Nothing is written;
    the request stays pending so an approver can reject it and the submitter
    can resubmit against the current state.

    `fields` is a list of field names whose current value no longer matches the
    request's recorded "old" value (empty when the object itself is gone).
    """
    def __init__(self, object_repr, fields, missing=False):
        self.object_repr = object_repr
        self.fields = list(fields)
        self.missing = missing
        if missing:
            message = _('%(object)s no longer exists.') % {'object': object_repr}
        else:
            message = _(
                '%(object)s was changed after this request was submitted (fields: %(fields)s). Approving the '
                'request would overwrite the newer values.'
            ) % {'object': object_repr, 'fields': ', '.join(self.fields)}
        super().__init__(message)


class ChangeApprovalRequired(Exception):
    """
    Raised from the pre_delete gate to abort a delete. Unlike the create/update path
    (which raises django.core.exceptions.ValidationError, natively caught by
    ModelForm), deletes in NetBox's generic ObjectDeleteView/BulkDeleteView call
    instance.delete() directly, outside of any form-clean cycle — so this is caught
    by ChangeApprovalMiddleware.process_exception() instead, which turns it into a
    redirect + a message.

    `change_request` may be *unsaved* (the new-pending-request case — see
    gating.gate()'s docstring for why it must not be saved before this exception
    is raised). The middleware saves it, once the transaction this delete was
    running in has finished rolling back.

    `locked=True` means `change_request` is instead a *pre-existing*, already-saved
    request blocking this one (ObjectLocked) — there's nothing new to save, just a
    different message to show.
    """
    def __init__(self, change_request, locked=False):
        self.change_request = change_request
        self.locked = locked
        super().__init__('This object cannot be deleted until the change request is decided.')


class AlreadyDecided(Exception):
    """The request stopped being pending (someone else decided, withdrew or
    updated it) while this decision was on its way."""


class CreatedObjectInUse(Exception):
    """
    A pending create can't be undone (rejected, sent back, withdrawn,
    expired) because other objects now depend on it: a device placed in a
    new rack that is being rejected, say. Nothing is changed; the dependent
    objects have to be dealt with first, or decided in the same batch.
    """
    def __init__(self, object_repr, dependents):
        self.object_repr = object_repr
        self.dependents = list(dependents)
        names = ', '.join(str(d) for d in self.dependents[:5])
        if len(self.dependents) > 5:
            names = _('%(names)s and %(count)d more') % {'names': names, 'count': len(self.dependents) - 5}
        super().__init__(_(
            '%(object)s cannot be deleted because other objects use it or belong to it: %(names)s. Decide, '
            'move or delete those objects first, or decide all of them together.'
        ) % {'object': object_repr, 'names': names})
