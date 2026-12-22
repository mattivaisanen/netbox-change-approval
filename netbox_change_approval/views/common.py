"""Helpers shared by the change request views."""
from django.contrib import messages
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.generic import View

from netbox.context import current_request
from utilities.htmx import htmx_partial
from utilities.views import ConditionalLoginRequiredMixin

from .. import background, permissions
from ..exceptions import AlreadyDecided, CreatedObjectInUse
from ..models import ChangeRequest, StatusChoices


class _AnyLoggedInUserCanView:
    """Change requests are readable by every logged-in user, without an admin
    having to grant NetBox's "view change request" permission first. Who can
    approve, reject or retract is still checked in those views."""
    def has_permission(self):
        return self.request.user.is_authenticated


_can_decide = permissions.can_decide


def _batch_targets(change_request, user=None):
    """
    The pending requests decided together with `change_request`: the rest of
    its bulk batch, limited to those `user` may act on. A bulk edit can touch
    objects routed to different approver groups (one rule per tenant, say);
    approving the batch must not decide requests meant for another group.
    The submitter (retracting) gets their own requests in the batch.

    `user` defaults to the user of the current web request.
    """
    if not change_request.batch_id:
        return [change_request]
    if user is None:
        user = getattr(current_request.get(), 'user', None)
    siblings = ChangeRequest.objects.filter(batch_id=change_request.batch_id, status=StatusChoices.PENDING)
    if user is None:
        return list(siblings)
    if change_request.submitted_by_id == user.pk:
        return list(siblings.filter(submitted_by=user))
    return [
        cr for cr in siblings
        if cr.pk == change_request.pk or permissions.can_decide(user, cr)
    ]


def _close_all(request, targets, method, *args):
    """
    Call `method` (reject, send_back, retract) on every request in `targets`
    (one request, or a whole batch), all or nothing. If any of them was
    decided by someone else in the meantime, nothing is changed and the user
    is told; returns False then.
    """
    from django.db import transaction

    try:
        with transaction.atomic():
            for change_request in removal_order(targets):
                getattr(change_request, method)(request.user, *args)
    except AlreadyDecided as e:
        messages.warning(request, _('No changes were made: %(error)s') % {'error': e})
        return False
    except CreatedObjectInUse as e:
        messages.error(request, _('No changes were made: %(error)s') % {'error': e})
        return False
    return True


removal_order = background.removal_order


def _default_return_url():
    # Where a decision lands when nothing more specific was requested (e.g.
    # decided straight from the detail page) — the queue, not the just-decided
    # request's own detail page, so approvers keep moving through the list
    # instead of bouncing back to a dead end each time.
    return reverse('plugins:netbox_change_approval:changerequest_list')


def _safe_return_url(url, fallback=None):
    """`url` if it is a path on this site, else `fallback` (default: the
    request list). return_url comes from the query string or a hidden form
    field, so without this a crafted link could send an approver to another
    site after deciding, or run a javascript: URL from the Cancel button."""
    if url and url_has_allowed_host_and_scheme(url, allowed_hosts=None):
        return url
    return fallback or _default_return_url()


def _confirm_page(request, template, context):
    """A confirmation as its own page, or only the pop-up dialog's contents
    when a page asked for it (see inc/confirm_modal.html). Both post to the
    same view, so the full page keeps working without JavaScript."""
    if htmx_partial(request):
        template = template.replace('netbox_change_approval/', 'netbox_change_approval/modal/', 1)
        context = {**context, 'form_url': request.get_full_path()}
    return render(request, template, context)


class _PopupRedirectMixin:
    """A redirect answering a pop-up's request (not allowed, already decided,
    nothing selected) moves the whole page there instead of loading that page
    into the dialog."""
    def dispatch(self, request, *args, **kwargs):
        response = super().dispatch(request, *args, **kwargs)
        if htmx_partial(request) and isinstance(response, HttpResponseRedirect):
            if _decided_in_place(request, response):
                # Sent from the dashboard widget: the page stays as it is.
                # The answer is NetBox's toast container with the success
                # message, and the widget drops the row itself.
                return HttpResponse(
                    render_to_string('inc/messages.html', request=request),
                    headers={'X-NBCA-Done': '1'},
                )
            return HttpResponse(headers={'HX-Redirect': response.url})
        return response


def _decided_in_place(request, response):
    """A pop-up's form asked to stay on its page (X-NBCA-Inplace) and the view
    succeeded: it went where the form said to go back to. Failures go
    somewhere else (usually the request's own page) and still move there."""
    if request.method != 'POST' or not request.headers.get('X-NBCA-Inplace'):
        return False
    return_url = request.POST.get('return_url')
    return bool(return_url) and response.url == _safe_return_url(return_url)


class _ChangeRequestDecisionView(_PopupRedirectMixin, ConditionalLoginRequiredMixin, View):
    def setup(self, request, *args, **kwargs):
        super().setup(request, *args, **kwargs)
        self.change_request = get_object_or_404(ChangeRequest, pk=kwargs['pk'])

    def _not_open(self, request):
        """Already decided or withdrawn (perhaps by someone else a moment
        ago): say so instead of a bare 404."""
        if self.change_request.status != StatusChoices.PENDING:
            messages.warning(request, _('Request #%(pk)s is already %(status)s. No changes were made.') % {
                'pk': self.change_request.pk, 'status': self.change_request.get_status_display().lower(),
            })
            return redirect(self.change_request.get_absolute_url())
        if background.is_busy(self.change_request):
            messages.info(request, _('A background job is processing the decision for this request. Wait '
                                     'until it is finished.'))
            return redirect(self.change_request.get_absolute_url())
        return None

    def _start_job(self, request, targets, decision, **kwargs):
        """Hand a big decision to the background worker (background.py) and
        show its progress on the request page."""
        try:
            background.start([targets], decision, request.user, **kwargs)
        except background.Busy as e:
            messages.info(request, str(e))
        else:
            text = (
                _('Changes being approved in the background: %(count)d. This page is updated when the job is '
                  'finished.')
                if decision == background.APPROVE else
                _('Changes being rejected in the background: %(count)d. This page is updated when the job is '
                  'finished.')
            )
            messages.info(request, text % {'count': len(targets)})
        return redirect(self.change_request.get_absolute_url())

    def check_permission(self, request):
        if (closed := self._not_open(request)) is not None:
            return closed
        if self.change_request.submitted_by_id == request.user.pk:
            messages.error(request, _('You cannot decide your own request. Another approver must decide it.'))
            return redirect(self.change_request.get_absolute_url())
        if not _can_decide(request.user, self.change_request):
            messages.error(request, _('You are not a member of the approver group of this request.'))
            return redirect(self.change_request.get_absolute_url())
        return None
