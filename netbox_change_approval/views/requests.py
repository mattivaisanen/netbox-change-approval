"""Change request lists, the request page and its tabs, comments."""
from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.generic import View

from netbox.object_actions import BulkExport
from netbox.views import generic
from utilities.views import ConditionalLoginRequiredMixin, register_model_view

from .. import (
    amend,
    approvals,
    background,
    changesets,
    components,
    features,
    filtersets,
    forms,
    inbox,
    notifications,
    permissions,
    placement,
    reviews,
    revision,
    serialization,
    tables,
)
from ..diff_display import _diff_rows, _field_label, mark_revision_changes
from ..models import ActionChoices, ChangeRequest, ChangeRequestComment, StatusChoices
from ..object_actions import BulkApprove, BulkReject
from .common import _AnyLoggedInUserCanView, _can_decide, _safe_return_url


@register_model_view(ChangeRequest, 'list', path='', detail=False)
class ChangeRequestListView(_AnyLoggedInUserCanView, generic.ObjectListView):
    queryset = ChangeRequest.objects.all()
    filterset = filtersets.ChangeRequestFilterSet
    filterset_form = forms.ChangeRequestFilterForm
    table = tables.ChangeRequestTable
    # Only the actions that have a page here.
    actions = (BulkExport,)

    def get_queryset(self, request):
        # Requests about object types you can view, plus your own and your
        # approver groups'. See permissions.visible_change_requests.
        return permissions.visible_change_requests(request.user, super().get_queryset(request))


@register_model_view(ChangeRequest, 'all', path='all', detail=False)
class AllChangeRequestsView(ChangeRequestListView):
    """The same list under its own address, for the menu. NetBox highlights a
    menu item whose address is the start of the current page's address, so
    linking the menu to change-requests/ lit "All Change Requests" up on the
    inbox and Approvals pages too (both live under change-requests/)."""


@register_model_view(ChangeRequest, 'mine', path='mine', detail=False)
class MyChangeRequestsView(View):
    """Old "My Requests" page, replaced by the Approval Inbox. Kept as a
    redirect so bookmarks and old links still work."""
    def get(self, request):
        return redirect(reverse('plugins:netbox_change_approval:changerequest_inbox'))


@register_model_view(ChangeRequest, 'approvals', path='approvals', detail=False)
class ApprovalsQueueView(_AnyLoggedInUserCanView, generic.ObjectListView):
    """"Approvals" nav tab: the actionable queue — pending requests routed to a
    group this user is in (every pending request, for a superuser)."""
    queryset = ChangeRequest.objects.filter(status=StatusChoices.PENDING)
    filterset = filtersets.ChangeRequestFilterSet
    filterset_form = forms.ChangeRequestFilterForm
    table = tables.ChangeRequestTable
    template_name = 'netbox_change_approval/changerequest_approvals.html'
    # Tick requests, then Approve/Reject Selected. Export kept; no add/import/
    # bulk edit/delete (requests come from edits elsewhere).
    actions = (BulkExport, BulkApprove, BulkReject)

    def get_queryset(self, request):
        return permissions.approver_queue(request.user, super().get_queryset(request))

    def get_extra_context(self, request):
        # Replaces the old top-right navbar ticker (see template_content.py) —
        # self.queryset is already this user's scoped, still-pending set at this
        # point (BaseMultiObjectView.dispatch() sets it before extra context is
        # built), so counting it is exactly what the old ticker counted.
        return {'pending_count': self.queryset.count()}


@register_model_view(ChangeRequest)
class ChangeRequestView(_AnyLoggedInUserCanView, generic.ObjectView):
    queryset = ChangeRequest.objects.all()

    # A request shows the object's field values, so you can open it if you
    # can view that object in NetBox (or submitted it / are its approver).
    # See permissions.can_view_change_request.

    def get(self, request, **kwargs):
        change_request = ChangeRequest.objects.filter(pk=kwargs.get('pk')).first()
        if change_request is not None and not permissions.can_view_change_request(request.user, change_request):
            messages.warning(
                request,
                _('You do not have permission to view this change request, because you cannot view its object.'),
            )
            return redirect(reverse('plugins:netbox_change_approval:changerequest_inbox'))
        if change_request is not None and request.user.is_authenticated:
            # Opening your own rejected request takes it out of your inbox count.
            inbox.mark_rejections_seen(request.user, ChangeRequest.objects.filter(pk=change_request.pk))
        return super().get(request, **kwargs)

    def get_extra_context(self, request, instance):
        batch_siblings = ChangeRequest.objects.none()
        if instance.batch_id:
            batch_siblings = permissions.visible_change_requests(
                request.user, ChangeRequest.objects.filter(batch_id=instance.batch_id),
            ).exclude(pk=instance.pk)
        conflict_fields, object_missing = [], False
        if instance.status == StatusChoices.PENDING and instance.action == ActionChoices.UPDATE:
            conflict_fields, object_missing = serialization.conflicts_for(
                instance.content_type, instance.object_id, instance.diff,
            )
        elif instance.status == StatusChoices.PENDING and instance.object_id is not None:
            # A pending create or delete whose object was removed since.
            model = instance.content_type.model_class()
            object_missing = model is not None and not model.objects.filter(pk=instance.object_id).exists()
        return {
            'diff_rows': mark_revision_changes(instance, _diff_rows(instance, conflict_fields)),
            'conflict_labels': [
                _field_label(instance.content_type.model_class(), f) for f in conflict_fields
            ],
            'object_missing': object_missing,
            'placement_rows': placement.placement_rows(instance),
            'rack_previews': placement.rack_previews(instance),
            'policy_rules': reviews.policy_rules(instance),
            'reviews': reviews.reviews(instance),
            'change_set': changesets.for_request(instance),
            # Unchanged placement (site › rack › ...) for the location line;
            # changed placement fields are rows of the change table already.
            'where': [
                row for row in placement.placement_rows(instance)
                if not row.get('changed') and row.get('value') is not None
                and hasattr(row.get('value'), 'get_absolute_url')
            ],
            'batch_siblings': batch_siblings,
            'decision_job': (decision_job := background.job_for(instance)),
            'decision_job_active': background.is_active(decision_job),
            'decision_job_problem': background.problem(instance, decision_job),
            'can_decide': _can_decide(request.user, instance),
            'has_approved': instance.has_approved(request.user),
            'approvals_so_far': approvals.approvers_so_far(instance),
            'comments': instance.comments.select_related('author'),
            'comment_form': forms.ChangeRequestCommentForm() if features.on(features.COMMENTS) else None,
            'components': components.component_summary(instance),
            'update_url': (
                amend.edit_url(instance) if amend.amendable(instance, request.user) else None
            ),
            'can_retract': (
                instance.status == StatusChoices.PENDING and instance.submitted_by_id == request.user.pk
            ),
            'can_revise': (
                instance.status == StatusChoices.RETURNED and instance.submitted_by_id == request.user.pk
            ),
            'revise_url': (
                revision.revise_url(instance) if instance.status == StatusChoices.RETURNED else None
            ),
        }


@register_model_view(ChangeRequest, 'mark_read', path='mark-read')
class ChangeRequestMarkReadView(ConditionalLoginRequiredMixin, View):
    """The dashboard widget's "Mark as read" on your rejected or expired
    request (and the rest of its batch): takes it out of the widget and the
    inbox count, the same as opening it."""
    def post(self, request, pk):
        if request.user.is_authenticated:
            change_request = ChangeRequest.objects.filter(pk=pk, submitted_by=request.user).first()
            if change_request is not None:
                targets = ChangeRequest.objects.filter(pk=change_request.pk)
                if change_request.batch_id:
                    targets = ChangeRequest.objects.filter(batch_id=change_request.batch_id)
                inbox.mark_rejections_seen(request.user, targets)
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return HttpResponse(status=204)
        return redirect(_safe_return_url(request.POST.get('return_url'), '/'))


@register_model_view(ChangeRequest, 'comment')
class ChangeRequestCommentView(ConditionalLoginRequiredMixin, View):
    """Add a comment to a request: ask or answer something without deciding
    it. Anyone who can open the request can comment. The submitter and the
    approver group are notified."""
    def post(self, request, pk):
        change_request = get_object_or_404(ChangeRequest, pk=pk)
        if not features.on(features.COMMENTS):
            messages.error(request, _('Comments are disabled.'))
            return redirect(change_request.get_absolute_url())
        if not request.user.is_authenticated or not permissions.can_view_change_request(request.user, change_request):
            messages.error(request, _('You do not have permission to view this change request.'))
            return redirect(reverse('plugins:netbox_change_approval:changerequest_inbox'))
        form = forms.ChangeRequestCommentForm(request.POST)
        if form.is_valid():
            comment = ChangeRequestComment.objects.create(
                change_request=change_request, author=request.user, text=form.cleaned_data['text'],
            )
            notifications.comment_added(comment)
            messages.success(request, _('The comment was added.'))
        else:
            messages.error(request, _('The comment was not added: %(errors)s') % {
                'errors': '; '.join(e for errors in form.errors.values() for e in errors),
            })
        return redirect(f'{change_request.get_absolute_url()}#comments')


#
# Changelog and journal tabs of a change request
#

class _VisibleRequestOnly:
    """NetBox adds Changelog and Journal tabs to every model. For a change
    request they show what it asks for (the changelog keeps its diff), so
    they follow the same visibility rule as the request page itself
    (permissions.can_view_change_request), not only NetBox's view permission
    on change requests."""
    def get(self, request, model, **kwargs):
        change_request = get_object_or_404(ChangeRequest, **kwargs)
        if not permissions.can_view_change_request(request.user, change_request):
            raise Http404
        return super().get(request, model, **kwargs)


class ChangeRequestChangeLogView(generic.ObjectChangeLogView):
    """A request mostly labels its object's changelog entries instead of
    writing its own (ChangeRequest.to_objectchange), so its tab lists those
    entries too (ChangeRequest.changelog_entries), newest first."""
    def get(self, request, model, **kwargs):
        from core.tables import ObjectChangeTable
        from utilities.views import get_default_template

        change_request = get_object_or_404(ChangeRequest, **kwargs)
        if not permissions.can_view_change_request(request.user, change_request):
            raise Http404
        entries = change_request.changelog_entries().restrict(request.user, 'view').prefetch_related(
            'user', 'changed_object_type',
        ).order_by('-time', '-pk')
        table = ObjectChangeTable(data=entries, orderable=False)
        table.configure(request)
        return render(request, 'extras/object_changelog.html', {
            'object': change_request,
            'table': table,
            'base_template': self.base_template or get_default_template(model),
            'tab': self.tab,
        })


class ChangeRequestJournalView(_VisibleRequestOnly, generic.ObjectJournalView):
    pass


def _guard_feature_tabs():
    from netbox.registry import registry

    replacements = {'changelog': ChangeRequestChangeLogView, 'journal': ChangeRequestJournalView}
    for entry in registry['views'].get('netbox_change_approval', {}).get('changerequest', []):
        if entry['name'] in replacements:
            entry['view'] = replacements[entry['name']]


_guard_feature_tabs()
