"""Approve, reject, send back, retract and schedule, one request or many."""
from django.contrib import messages
from django.core.exceptions import FieldDoesNotExist, ValidationError
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _
from django.views.generic import View

from utilities.forms.forms import ConfirmationForm
from utilities.views import ConditionalLoginRequiredMixin, register_model_view

from .. import approvals, background, features, filtersets, forms, permissions, revision
from ..exceptions import ChangeConflict
from ..models import ChangeRequest, StatusChoices
from .common import (
    _batch_targets,
    _can_decide,
    _ChangeRequestDecisionView,
    _close_all,
    _confirm_page,
    _default_return_url,
    _PopupRedirectMixin,
    _safe_return_url,
)


@register_model_view(ChangeRequest, 'approve')
class ChangeRequestApproveView(_ChangeRequestDecisionView):
    def check_permission(self, request):
        if (denied := super().check_permission(request)) is not None:
            return denied
        if self.change_request.scheduled_for is not None:
            messages.warning(request, _('This request is already approved and scheduled. Use Apply Now or '
                                        'Cancel Schedule.'))
            return redirect(self.change_request.get_absolute_url())
        if self.change_request.has_approved(request.user):
            messages.warning(request, _('You already approved this request. Another approver must also '
                                        'approve it.'))
            return redirect(self.change_request.get_absolute_url())
        return None

    def _updated_since(self, request, targets, seen):
        """Send the approver back to the request if any target is at another
        revision than the one they saw ({pk: revision})."""
        for change_request in targets:
            if seen.get(change_request.pk) != change_request.revision:
                messages.warning(request, approvals.updated_message(change_request))
                return redirect(self.change_request.get_absolute_url())
        return None

    def get(self, request, pk):
        if (denied := self.check_permission(request)) is not None:
            return denied
        targets = _batch_targets(self.change_request)
        # The page that linked here says which revisions it showed.
        seen = approvals.parse_revisions(request.GET.get('seen'))
        shown = [cr for cr in targets if cr.pk in seen]
        if (updated := self._updated_since(request, shown, seen)) is not None:
            return updated
        return _confirm_page(request, 'netbox_change_approval/changerequest_approve.html', {
            'object': self.change_request,
            'form': forms.ChangeRequestApproveForm(
                initial={**request.GET.dict(), 'seen': approvals.format_revisions(targets)},
            ),
            'return_url': _safe_return_url(request.GET.get('return_url')),
            'button_class': 'success',
            'batch_count': len(targets),
        })

    def post(self, request, pk):
        if (denied := self.check_permission(request)) is not None:
            return denied
        if request.POST.get('apply_at') and not features.on(features.SCHEDULED_APPROVALS):
            # A page opened before the feature was turned off: don't apply
            # now what the approver meant for later.
            messages.error(request, _('Scheduled approvals are disabled. No requests were approved.'))
            return redirect(self.change_request.get_absolute_url())
        form = forms.ChangeRequestApproveForm(request.POST)
        if not form.is_valid():
            messages.error(request, _('The request could not be processed: %(errors)s') % {
                'errors': '; '.join(e for errors in form.errors.values() for e in errors),
            })
            return redirect(self.change_request.get_absolute_url())

        apply_at = form.cleaned_data.get('apply_at')
        if apply_at is not None and timezone.is_naive(apply_at):
            apply_at = timezone.make_aware(apply_at)
        targets = _batch_targets(self.change_request)
        seen = approvals.parse_revisions(form.cleaned_data['seen'])
        if (updated := self._updated_since(request, targets, seen)) is not None:
            return updated
        if background.use_for(len(targets)):
            return self._start_job(request, targets, background.APPROVE, apply_at=apply_at, revisions=seen)
        try:
            # All-or-nothing for a batch: one conflict or validation failure
            # rolls back every change already applied in this batch (and the
            # approvals just recorded), and every request stays pending.
            result = approvals.approve(targets, request.user, apply_at=apply_at, revisions=seen)
        except ChangeConflict as e:
            messages.error(request, _('The change was not applied: %(error)s Reject this request and submit '
                                      'the change again.') % {'error': e})
            return redirect(self.change_request.get_absolute_url())
        except (ValidationError, FieldDoesNotExist) as e:
            messages.error(
                request, _('The change was not applied: '
                           '%(error)s') % {'error': '; '.join(getattr(e, 'messages', [str(e)]))}
            )
            return redirect(self.change_request.get_absolute_url())
        except approvals.AlreadyDecided as e:
            messages.warning(request, str(e))
            return redirect(self.change_request.get_absolute_url())
        if result.applied:
            messages.success(request, _('Changes approved and applied: %(count)d.') % {'count': len(targets)})
        elif result.scheduled_for:
            messages.success(request, _('Changes approved: %(count)d. They will be applied at %(when)s.') % {
                'count': len(targets),
                'when': date_format(timezone.localtime(result.scheduled_for), 'SHORT_DATETIME_FORMAT'),
            })
        else:
            messages.success(request, _(
                'Your approval was recorded (%(have)d of %(need)d). Approvals still needed before the change '
                'is applied: %(left)d.'
            ) % {'have': result.have, 'need': result.need, 'left': result.need - result.have})
        return redirect(_safe_return_url(form.cleaned_data.get('return_url')))


@register_model_view(ChangeRequest, 'schedule')
class ChangeRequestScheduleView(ConditionalLoginRequiredMixin, View):
    """A scheduled request (scheduling.py): apply it now, or cancel the
    schedule."""
    def post(self, request, pk):
        from .. import scheduling

        change_request = get_object_or_404(
            ChangeRequest.objects.filter(status=StatusChoices.PENDING, scheduled_for__isnull=False), pk=pk,
        )
        if not (_can_decide(request.user, change_request) or change_request.scheduled_by_id == request.user.pk):
            messages.error(request, _('You do not have permission to change the schedule of this request.'))
            return redirect(change_request.get_absolute_url())
        if request.POST.get('action') == 'apply_now':
            change_request.scheduled_by = request.user
            applied = scheduling.apply_scheduled(change_request)
            if applied:
                messages.success(request, _('The change was applied.'))
            elif applied is None:
                messages.info(request, _('Another user already decided this request or canceled its schedule.'))
            else:
                messages.error(request, _('The change could not be applied, and its schedule was canceled. '
                                          'See the request for details.'))
        else:
            scheduling.cancel(change_request)
            messages.info(request, _('The schedule was canceled. The request needs a decision again.'))
        return redirect(change_request.get_absolute_url())


@register_model_view(ChangeRequest, 'reject')
class ChangeRequestRejectView(_ChangeRequestDecisionView):
    def get(self, request, pk):
        if (denied := self.check_permission(request)) is not None:
            return denied
        targets = _batch_targets(self.change_request)
        return _confirm_page(request, 'netbox_change_approval/changerequest_reject.html', {
            'object': self.change_request,
            'form': forms.ChangeRequestRejectForm(initial=request.GET),
            'return_url': _safe_return_url(request.GET.get('return_url')),
            'batch_count': len(targets),
        })

    def post(self, request, pk):
        if (denied := self.check_permission(request)) is not None:
            return denied
        form = forms.ChangeRequestRejectForm(request.POST)
        if not form.is_valid():
            return _confirm_page(request, 'netbox_change_approval/changerequest_reject.html', {
                'object': self.change_request,
                'form': form,
                'return_url': _safe_return_url(request.POST.get('return_url')),
                'batch_count': len(_batch_targets(self.change_request)),
            })

        targets = _batch_targets(self.change_request)
        if background.use_for(len(targets)):
            return self._start_job(request, targets, background.REJECT, comment=form.cleaned_data['comment'])
        if not _close_all(request, targets, 'reject', form.cleaned_data['comment']):
            return redirect(self.change_request.get_absolute_url())
        messages.success(request, _('Changes rejected: %(count)d.') % {'count': len(targets)})
        return redirect(_safe_return_url(form.cleaned_data.get('return_url')))


@register_model_view(ChangeRequest, 'retract')
class ChangeRequestRetractView(_ChangeRequestDecisionView):
    """
    Lets the original submitter withdraw their own still-pending request — a
    different permission check from approve/reject (submitter, not approver
    group member), so this overrides check_permission() rather than reusing
    _can_decide(). No comment field: unlike a rejection, there's no one else
    to explain the decision to.
    """
    def check_permission(self, request):
        if (closed := self._not_open(request)) is not None:
            return closed
        if self.change_request.submitted_by_id != request.user.pk:
            messages.error(request, _('You can only withdraw your own requests.'))
            return redirect(self.change_request.get_absolute_url())
        return None

    def get(self, request, pk):
        if (denied := self.check_permission(request)) is not None:
            return denied
        targets = _batch_targets(self.change_request)
        return _confirm_page(request, 'netbox_change_approval/changerequest_retract.html', {
            'object': self.change_request,
            'form': ConfirmationForm(initial=request.GET),
            'return_url': _safe_return_url(request.GET.get('return_url')),
            'batch_count': len(targets),
        })

    def post(self, request, pk):
        if (denied := self.check_permission(request)) is not None:
            return denied
        form = ConfirmationForm(request.POST)
        if not form.is_valid():
            messages.error(request, _('The request could not be processed.'))
            return redirect(_default_return_url())

        targets = _batch_targets(self.change_request)
        if request.POST.get('then') == 'edit':
            # Same as an approver sending it back, without a note: the
            # submitter lands on the prefilled form and saving it resubmits
            # this same request (see revision.py).
            if not _close_all(request, targets, 'send_back', ''):
                return redirect(self.change_request.get_absolute_url())
            return redirect(reverse(
                'plugins:netbox_change_approval:changerequest_revise', kwargs={'pk': self.change_request.pk},
            ))
        if not _close_all(request, targets, 'retract'):
            return redirect(self.change_request.get_absolute_url())
        messages.success(request, _('Changes withdrawn: %(count)d.') % {'count': len(targets)})
        return redirect(_safe_return_url(form.cleaned_data.get('return_url')))


@register_model_view(ChangeRequest, 'sendback', path='send-back')
class ChangeRequestSendBackView(_ChangeRequestDecisionView):
    """Approver asks the submitter to revise. Like reject (comment required,
    whole batch), but the submitter can resubmit the same request."""
    template_name = 'netbox_change_approval/changerequest_sendback.html'

    def check_permission(self, request):
        if not features.on(features.SEND_BACK):
            messages.error(request, _('Sending requests back is disabled. Reject the request instead.'))
            return redirect(self.change_request.get_absolute_url())
        return super().check_permission(request)

    def _render(self, request, form, return_url):
        return _confirm_page(request, self.template_name, {
            'object': self.change_request,
            'form': form,
            'return_url': return_url,
            'button_class': 'warning',
            'batch_count': len(_batch_targets(self.change_request)),
        })

    def get(self, request, pk):
        if (denied := self.check_permission(request)) is not None:
            return denied
        return self._render(
            request, forms.ChangeRequestSendBackForm(initial=request.GET),
            _safe_return_url(request.GET.get('return_url')),
        )

    def post(self, request, pk):
        if (denied := self.check_permission(request)) is not None:
            return denied
        form = forms.ChangeRequestSendBackForm(request.POST)
        if not form.is_valid():
            return self._render(request, form, _safe_return_url(request.POST.get('return_url')))

        targets = _batch_targets(self.change_request)
        if not _close_all(request, targets, 'send_back', form.cleaned_data['comment']):
            return redirect(self.change_request.get_absolute_url())
        messages.success(
            request,
            _('Changes sent back to %(user)s for revision: %(count)d.') % {
                'count': len(targets), 'user': self.change_request.submitted_by or _('the submitter'),
            },
        )
        return redirect(_safe_return_url(form.cleaned_data.get('return_url')))


class _SentBackView(_PopupRedirectMixin, ConditionalLoginRequiredMixin, View):
    """Base for the submitter's two choices on a sent-back request."""
    def setup(self, request, *args, **kwargs):
        super().setup(request, *args, **kwargs)
        self.change_request = get_object_or_404(
            ChangeRequest.objects.filter(status=StatusChoices.RETURNED), pk=kwargs['pk'],
        )

    def check_permission(self, request):
        if self.change_request.submitted_by_id != request.user.pk:
            messages.error(request, _('Only the submitter can revise or discard this request.'))
            return redirect(self.change_request.get_absolute_url())
        return None


@register_model_view(ChangeRequest, 'revise')
class ChangeRequestReviseView(_SentBackView):
    """Opens NetBox's own add/edit/delete page for the object, prefilled with
    what was submitted. Saving it resubmits this same request (revision.py)."""
    def get(self, request, pk):
        if (denied := self.check_permission(request)) is not None:
            return denied
        url = revision.revise_url(self.change_request)
        if url is None:
            messages.error(request, _('The object of this request no longer exists. Discard the request '
                                      'instead.'))
            return redirect(self.change_request.get_absolute_url())
        if self.change_request.decision_comment:
            messages.info(request, revision.revise_message(self.change_request))
        return redirect(url)


@register_model_view(ChangeRequest, 'discard')
class ChangeRequestDiscardView(_SentBackView):
    def get(self, request, pk):
        if (denied := self.check_permission(request)) is not None:
            return denied
        return _confirm_page(request, 'netbox_change_approval/changerequest_discard.html', {
            'object': self.change_request,
            'form': ConfirmationForm(initial=request.GET),
            'return_url': _safe_return_url(request.GET.get('return_url'), self.change_request.get_absolute_url()),
        })

    def post(self, request, pk):
        if (denied := self.check_permission(request)) is not None:
            return denied
        form = ConfirmationForm(request.POST)
        if not form.is_valid():
            messages.error(request, _('The request could not be processed.'))
            return redirect(self.change_request.get_absolute_url())
        targets = [self.change_request]
        if self.change_request.batch_id:
            targets = list(ChangeRequest.objects.filter(
                batch_id=self.change_request.batch_id, status=StatusChoices.RETURNED,
                submitted_by_id=request.user.pk,
            ))
        if not _close_all(request, targets, 'retract'):
            return redirect(self.change_request.get_absolute_url())
        messages.success(request, _('Changes discarded: %(count)d.') % {'count': len(targets)})
        return redirect(_safe_return_url(
            form.cleaned_data.get('return_url'), reverse('plugins:netbox_change_approval:changerequest_inbox'),
        ))


class _BulkDecisionView(_PopupRedirectMixin, ConditionalLoginRequiredMixin, View):
    """
    "Approve Selected" / "Reject Selected" under the Approvals list. The list
    posts the ticked pks (or `_all` for everything matching the filter); this
    shows a confirmation page, and its own post (with `_confirm`) decides.

    Only pending requests you may decide are touched. A ticked request in a
    bulk batch takes the rest of its batch along, as on its own page. Each
    request (or batch) is decided on its own: one that can't be applied
    (changed since submission, say) stays pending and the others go ahead.
    """
    decision = None  # 'approve' or 'reject'
    template_name = 'netbox_change_approval/changerequest_bulk_decision.html'

    def _selected(self, request):
        queue = permissions.approver_queue(
            request.user, ChangeRequest.objects.filter(status=StatusChoices.PENDING),
        )
        if request.POST.get('_all'):
            return queue.filter(
                pk__in=filtersets.ChangeRequestFilterSet(request.GET, queue, request=request).qs.values('pk'),
            )
        return queue.filter(pk__in=[pk for pk in request.POST.getlist('pk') if str(pk).isdecimal()])

    @staticmethod
    def _groups(selected):
        """Selected requests grouped into units decided together (a batch, or
        a single request), in list order."""
        groups, seen = [], set()
        for change_request in selected.order_by('-submitted_at'):
            if change_request.pk in seen:
                continue
            members = _batch_targets(change_request)
            seen.update(cr.pk for cr in members)
            groups.append(members)
        return groups

    def _return_url(self, request):
        # A plain "starts with one slash" check lets "/\evil.example" through,
        # which browsers treat like "//evil.example".
        return _safe_return_url(
            request.POST.get('return_url'),
            reverse('plugins:netbox_change_approval:changerequest_approvals'),
        )

    def post(self, request):
        selected = self._selected(request)
        return_url = self._return_url(request)
        if not selected.exists():
            messages.warning(request, _('You cannot decide any of the selected requests.'))
            return redirect(return_url)

        form = forms.ChangeRequestBulkRejectForm(request.POST) if self.decision == 'reject' else None
        if '_confirm' not in request.POST or (form is not None and not form.is_valid()):
            return _confirm_page(
                request,
                self.template_name,
                {
                    'decision': self.decision,
                    'seen': approvals.format_revisions(cr for group in self._groups(selected) for cr in group),
                    'selected': list(selected.order_by('-submitted_at').select_related('submitted_by', 'content_type')),
                    'pks': list(selected.values_list('pk', flat=True)),
                    'form': form
                    if form is not None and '_confirm' in request.POST
                    else forms.ChangeRequestBulkRejectForm(),
                    'return_url': return_url,
                },
            )

        groups = self._groups(selected)
        # Requests a background job is deciding already are left alone.
        busy = background.busy_pks(cr.pk for group in groups for cr in group)
        if busy:
            groups = [group for group in groups if not any(cr.pk in busy for cr in group)]
            messages.info(request, _('Changes skipped because a background job is already processing them: '
                                     '%(count)d.') % {
                'count': len(busy),
            })
        comment = form.cleaned_data['comment'] if form is not None else ''
        seen = approvals.parse_revisions(request.POST.get('seen'))
        count = sum(len(group) for group in groups)
        if groups and background.use_for(count):
            try:
                job = background.start(groups, self.decision, request.user, comment=comment, revisions=seen)
            except background.Busy as e:
                messages.info(request, str(e))
                return redirect(return_url)
            text = (
                _('Changes being approved in the background: %(count)d. Progress: <a href="%(url)s">job '
                  '#%(job)s</a>.')
                if self.decision == 'approve' else
                _('Changes being rejected in the background: %(count)d. Progress: <a href="%(url)s">job '
                  '#%(job)s</a>.')
            )
            messages.info(request, mark_safe(text % {
                'count': count, 'url': job.get_absolute_url(), 'job': job.pk,
            }))
            return redirect(return_url)

        outcome = background.decide(groups, self.decision, request.user, comment=comment, revisions=seen)
        done, recorded, failed = outcome.done, outcome.recorded, outcome.failed

        if self.decision == 'reject':
            messages.success(request, _('Changes rejected: %(count)d.') % {'count': done})
        elif done:
            messages.success(request, _('Changes approved and applied: %(count)d.') % {'count': done})
        if recorded:
            messages.info(
                request,
                _('Approval recorded for changes that need more approvals before they are applied: %(count)d.')
                % {'count': recorded},
            )
        if failed:
            messages.error(
                request,
                _('These requests were not changed: %(errors)s') % {'errors': ' '.join(failed)},
            )
        return redirect(return_url)


@register_model_view(ChangeRequest, 'bulk_approve', path='approve', detail=False)
class ChangeRequestBulkApproveView(_BulkDecisionView):
    decision = 'approve'


@register_model_view(ChangeRequest, 'bulk_reject', path='reject', detail=False)
class ChangeRequestBulkRejectView(_BulkDecisionView):
    decision = 'reject'
