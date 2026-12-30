from contextlib import contextmanager
from urllib.parse import urlparse
from uuid import uuid4

from django.contrib import messages
from django.http import HttpResponseRedirect, JsonResponse
from django.shortcuts import redirect
from django.urls import Resolver404, resolve
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _

from netbox.views.generic import BulkDeleteView, BulkEditView, BulkImportView, BulkRenameView, ObjectEditView
from utilities.api import is_api_request

from .bulk import BatchCollector, collecting
from .context import OWN_MESSAGES_ATTR, batch_scope
from .discovery import is_gated_model
from .exceptions import ChangeApprovalRequired
from .titles import object_url

BULK_VIEW_CLASSES = (BulkEditView, BulkDeleteView, BulkImportView, BulkRenameView)


def bulk_view_mode(view_class):
    """The BatchCollector mode for a bulk edit/import/delete view, else None."""
    if not view_class or not issubclass(view_class, BULK_VIEW_CLASSES):
        return None
    return BatchCollector.HOLD if issubclass(view_class, BulkImportView) else BatchCollector.RAISE


@contextmanager
def background_job_scope(request):
    """
    NetBox request processor (registered in __init__.py). NetBox can run a bulk
    edit/import/delete, or a REST API bulk write, as a background job. The
    worker calls the view directly, without any middleware, so
    ChangeApprovalMiddleware never set up the per-object handling for it: the
    first object needing approval failed the whole job, and nothing was
    queued. Request processors do run in the worker, so this sets up the same
    handling there. The job log gets the summary the web UI would have shown.

    In a normal web request this runs too, around the middleware; the
    middleware's own handling then takes over, so this only acts for jobs
    and API bulk writes.
    """
    match = ChangeApprovalMiddleware._resolve_match(request)
    if ChangeApprovalMiddleware._is_api_bulk_write(request, match):
        with collecting(BatchCollector.REFUSE):
            yield
        return
    job = getattr(request, 'job', None)
    mode = bulk_view_mode(getattr(match.func, 'view_class', None) if match else None)
    if job is None or mode is None:
        yield
        return
    with batch_scope(uuid4()), collecting(mode) as collector:
        yield
    _log_batch(job, collector)


def _log_batch(job, collector):
    from .models import ChangeRequest

    logger = getattr(job, 'logger', None)
    if logger is None:
        return
    queued = list(ChangeRequest.objects.filter(pk__in=[cr.pk for cr in collector.queued]).order_by('pk'))
    if queued:
        logger.info(
            f"Changes submitted for approval and not saved yet: {len(queued)} (requests "
            f"{', '.join((f'#{cr.pk}' for cr in queued))})."
        )
    if collector.locked:
        logger.warning(
            "Objects skipped because they already have a change waiting for approval: "
            f"{len(collector.locked)} (requests {', '.join((f'#{cr.pk}' for cr in collector.locked))})."
        )


class ChangeApprovalMiddleware:
    """
    Four jobs:

    1. Detect bulk edit/import/delete requests up front (by resolving the URL
       ourselves — resolver_match isn't populated this early in the normal
       middleware chain) and open a shared batch_id for the duration of the
       request, so every object touched by that one bulk action is grouped under
       one ChangeRequest.batch_id instead of each creating an unrelated row.

    2. On a GET to a gated model's *add* view with no return_url already set,
       redirect once to the same URL with `?return_url=<wherever the user came
       from>` appended — see _redirect_add_with_return_url for why.

    3. After a gated create, drop the view's own generic "Created <Model> <obj>"
       flash message, leaving just signals.py's more informative one — see
       _drop_duplicate_create_message for why both exist in the first place.

    4. Catch ChangeApprovalRequired, raised from the pre_delete gate (signals.py)
       to abort a delete that needs approval. Unlike the create/update path (a
       plain ValidationError, natively caught and displayed by Django's ModelForm),
       a delete has no form-clean cycle to catch it, so this is the backstop.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    #: Whether this process has synced the approver menu permission yet
    #: (see __init__.py: not done while apps load).
    _approver_permission_synced = False

    def _sync_approver_permission_once(self):
        if ChangeApprovalMiddleware._approver_permission_synced:
            return
        ChangeApprovalMiddleware._approver_permission_synced = True
        from .permissions import sync_is_approver_permission
        try:
            sync_is_approver_permission()
        except Exception:
            import logging
            logging.getLogger('netbox_change_approval').exception('Could not sync the approver permission')

    def __call__(self, request):
        self._sync_approver_permission_once()
        match = self._resolve_match(request)
        view_class = getattr(match.func, 'view_class', None) if match else None

        if self._is_api_bulk_write(request, match):
            # See BatchCollector.REFUSE.
            with collecting(BatchCollector.REFUSE):
                return self.get_response(request)

        if (mode := bulk_view_mode(view_class)) is not None:
            with batch_scope(uuid4()), collecting(mode) as collector:
                response = self.get_response(request)
            self._report_batch(request, collector)
            return response

        if view_class and issubclass(view_class, ObjectEditView):
            redirected = self._redirect_add_with_return_url(request, view_class, match)
            if redirected is not None:
                return redirected

        response = self.get_response(request)
        self._drop_duplicate_create_message(request)
        return response

    @staticmethod
    def _drop_duplicate_create_message(request):
        """
        For a gated create, signals.finish_pending_create says what was created
        and who approves it (context.say_instead_of_netbox). NetBox then adds
        its own "Created <Model> <obj>", which says less, so only ours is kept.

        Reads every message through the public get_messages() and queues ours
        again: once a message storage has been read, only messages added after
        that are shown.
        """
        own = getattr(request, OWN_MESSAGES_ATTR, None)
        if not own or getattr(request, '_messages', None) is None:
            return
        for m in [m for m in messages.get_messages(request) if str(m.message) in own]:
            messages.add_message(request, m.level, m.message, extra_tags=m.extra_tags)

    @staticmethod
    def _report_batch(request, collector):
        """
        One summary for a bulk action that skipped objects needing approval
        (see bulk.py). NetBox's own "Updated/Deleted/Imported N objects" message
        counts the queued objects as done, so it is replaced. When objects were
        only skipped as locked, NetBox's message stays and a warning is added.
        """
        from .models import ChangeRequest

        if not collector.queued and not collector.locked:
            return
        if getattr(request, '_messages', None) is None:
            return

        queued = list(
            ChangeRequest.objects.filter(pk__in=[cr.pk for cr in collector.queued]).order_by('pk')
        )
        if collector.queued and not queued:
            return  # the bulk action failed and rolled back; NetBox already showed why

        if queued:
            kept = [m for m in messages.get_messages(request) if m.level != messages.SUCCESS]
            for m in kept:
                messages.add_message(request, m.level, m.message, extra_tags=m.extra_tags)

            approvers = ', '.join(dict.fromkeys(str(cr.approver_names) for cr in queued))
            ids = ', '.join(f'#{cr.pk}' for cr in queued)
            messages.success(
                request,
                _('Changes submitted for approval: %(count)d (requests %(ids)s). Approvers: %(approvers)s.') % {
                    'count': len(queued), 'ids': ids, 'approvers': approvers,
                },
            )
            if collector.applied:
                messages.info(
                    request,
                    _('Other objects saved without approval: %(count)d.') % {'count': collector.applied},
                )
        if collector.locked:
            ids = ', '.join(f'#{cr.pk}' for cr in collector.locked)
            messages.warning(
                request,
                _(
                    'Objects skipped because they already have a change waiting for approval: %(count)d '
                    '(requests %(ids)s). Those requests must be decided first.'
                ) % {'count': len(collector.locked), 'ids': ids},
            )

    @staticmethod
    def _is_api_bulk_write(request, match):
        """A REST API update or delete sent to a list endpoint (many objects)."""
        if match is None or request.method not in ('PUT', 'PATCH', 'DELETE'):
            return False
        if 'pk' in match.kwargs:
            return False
        try:
            return is_api_request(request)
        except Exception:  # no API URLs configured
            return False

    @staticmethod
    def _resolve_match(request):
        path = getattr(request, 'path_info', None) or getattr(request, 'path', None)
        if not path:
            return None
        try:
            return resolve(path)
        except Resolver404:
            return None

    @staticmethod
    def _redirect_add_with_return_url(request, view_class, match):
        """
        NetBox's generic ObjectEditView redirects to the new object's own detail
        page on success unless the form carried a `return_url` — fine for a normal
        create, but for a *gated* one, landing back on a list is what lets someone
        add several objects in a row without each one bouncing them off to a
        single-object page (which also tempts re-clicking "Add" if it's not
        obvious the first one already went through — see docs/usage.md "As an
        editor"). Rather than hardcode per-model redirect targets,
        reuse whatever page the user actually came from: on the initial GET to the
        add form (not a POST, and only when the URL doesn't already carry a
        return_url — e.g. from a "Clone" link), redirect once to the same URL with
        `?return_url=<Referer>` appended. NetBox's own form/view honors that
        return_url for both the Cancel button and the post-save redirect — no
        further plugin code needed once it's there.
        """
        if request.method != 'GET' or 'return_url' in request.GET:
            return None
        if match.kwargs.get('pk'):
            return None  # this is an edit view, not an add view
        queryset = getattr(view_class, 'queryset', None)
        model = queryset.model if queryset is not None else None
        if model is None or not is_gated_model(model):
            return None
        referer = request.META.get('HTTP_REFERER')
        if not referer or not url_has_allowed_host_and_scheme(
            referer, allowed_hosts={request.get_host()}, require_https=request.is_secure(),
        ):
            return None
        # NetBox's own return_url handling (utilities.views.get_return_url(),
        # via utilities.request.safe_for_redirect()) calls
        # url_has_allowed_host_and_scheme(url, allowed_hosts=None) — which,
        # unlike our same-origin check above, rejects *any* absolute URL
        # outright (allowed_hosts=None means "no host is ever acceptable"),
        # relative-only by design. Strip the scheme/host before handing it off,
        # or NetBox would silently discard it and fall back to the created
        # object's own page — exactly the redirect this is meant to avoid.
        parsed = urlparse(referer)
        relative_referer = parsed.path + (f'?{parsed.query}' if parsed.query else '')
        params = request.GET.copy()
        params['return_url'] = relative_referer
        return HttpResponseRedirect(f'{request.path}?{params.urlencode()}')

    def process_exception(self, request, exception):
        if not isinstance(exception, ChangeApprovalRequired):
            return None

        change_request = exception.change_request

        # The transaction this delete was running in (NetBox's delete collector —
        # see netbox/models/deletion.py) has already rolled back by the time an
        # exception reaches a middleware's process_exception, which is exactly why
        # the save is deferred to here rather than done in the signal handler that
        # raised this (see gating.gate() / signals.gate_delete).
        if change_request.pk is None:
            change_request.save()

        if is_api_request(request):
            return self._api_response(request, change_request, exception.locked)

        if exception.locked:
            messages.error(
                request,
                _(
                    'This object has a change waiting for approval (request #%(pk)s). That request must be '
                    'decided or withdrawn before you can delete the object.'
                ) % {'pk': change_request.pk},
            )
        elif getattr(change_request, '_nbca_amended', False):
            # The submitter updated their own pending request (amend.py).
            messages.success(
                request,
                _('Request #%(pk)s was updated (revision %(rev)s) and sent to the approvers again.') % {
                    'pk': change_request.pk, 'rev': change_request.revision,
                },
            )
        else:
            # Auto-approved deletes never reach here — gate() lets those proceed
            # normally instead of raising (see its docstring) — so this is always
            # a genuinely new pending request.
            messages.success(
                request,
                _('The change was submitted for approval. Approvers: %(approvers)s.') % {
                    'approvers': change_request.approver_names,
                },
            )

        # Redirect to the object itself (still intact — the delete was blocked),
        # not the ChangeRequest's own page: the user attempting this delete
        # already has view permission on the object (that's how they got here),
        # but very likely does *not* have view permission on this plugin's
        # ChangeRequest model unless an admin granted it separately — redirecting
        # there would trade a friendly message for a 403. The object's own detail
        # page also now shows the pending-change banner, which is more useful
        # anyway.
        model = change_request.content_type.model_class()
        try:
            obj = model.objects.get(pk=change_request.object_id)
            return redirect(object_url(obj) or change_request.get_absolute_url())
        except model.DoesNotExist:
            return redirect(change_request.get_absolute_url())

    @staticmethod
    def _api_response(request, change_request, locked):
        """
        REST API clients get JSON, not a redirect to an HTML page: 202 Accepted
        when the change was submitted for approval (nothing changed yet), 409
        Conflict when the object already has a pending change.
        """
        if locked:
            detail = _(
                'This object already has a change waiting for approval (request #%(pk)s). That request must '
                'be decided or withdrawn before you can make another change.'
            )
        else:
            detail = _(
                'The change was submitted for approval as request #%(pk)s. The object does not change until '
                'the request is approved.'
            )
        body = {
            'detail': detail % {'pk': change_request.pk},
            'change_request': {
                'id': change_request.pk,
                'action': change_request.action,
                'status': change_request.status,
                'object_id': change_request.object_id,
                'display_url': request.build_absolute_uri(change_request.get_absolute_url()),
                'approver_group': (
                    change_request.approver_group.name if change_request.approver_group_id else None
                ),
            },
        }
        return JsonResponse(body, status=409 if locked else 202)
