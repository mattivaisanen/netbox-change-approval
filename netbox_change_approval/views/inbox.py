"""The Approval Inbox and the live refresh of its count and the widget."""
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.generic import View

from utilities.views import ConditionalLoginRequiredMixin, register_model_view

from .. import gating, inbox
from ..diff_display import _diff_rows, mark_revision_changes, prefetch_display_names
from ..models import ApprovalRule, ChangeRequest


def _set_group_url(user):
    """Where a superuser sets the missing default approver group, else None."""
    if not user.is_superuser or gating._default_approver_group() is not None:
        return None
    rule = ApprovalRule.get_default()
    if rule is None:
        return None
    inbox_url = reverse('plugins:netbox_change_approval:changerequest_inbox')
    return f"{reverse('plugins:netbox_change_approval:approvalrule_edit', args=[rule.pk])}?return_url={inbox_url}"


def _with_param(request, name, value):
    """This page's query string with `name` set to `value`."""
    params = request.GET.copy()
    params[name] = str(value)
    return params.urlencode()


@register_model_view(ChangeRequest, 'inbox', path='inbox', detail=False)
class InboxView(ConditionalLoginRequiredMixin, View):
    """The Approval Inbox (see inbox.py), linked from the navbar button."""
    def get(self, request):
        if not request.user.is_authenticated:
            return redirect(f"{reverse('login')}?next={request.path}")
        user = request.user
        sections = []
        for key, title, queryset, counted in inbox.inbox_sections(user):
            total = inbox.item_count(queryset)
            pages = inbox.page_count(total)
            try:
                page = min(max(1, int(request.GET.get(f'{key}_page', 1))), pages)
            except (TypeError, ValueError):
                page = 1
            items = inbox.group_items(queryset, page=page)
            members = [member for item in items for member in item['members']]
            names = prefetch_display_names(members)
            from ..titles import attach_titles
            attach_titles(members)
            for member in members:
                # Shown by the row's quick-view toggle.
                member.quick_rows = mark_revision_changes(member, _diff_rows(member, names=names), names)
            sections.append({
                'key': key,
                'title': title,
                'counted': counted,
                'items': items,
                'total': total,
                'page': page,
                'pages': pages,
                'page_param': f'{key}_page',
                'prev_query': _with_param(request, f'{key}_page', page - 1) if page > 1 else None,
                'next_query': _with_param(request, f'{key}_page', page + 1) if page < pages else None,
            })
        from .. import worksheet

        field_work, field_work_total = None, 0
        if worksheet.enabled():
            # The people who do the work: the submitter of each approved
            # request. Approvers don't need it in their inbox; the work
            # sheet page still lists everything a user may see.
            open_tasks = worksheet.open_tasks().filter(change_request__submitted_by=user)
            field_work_total = open_tasks.count()
            field_work = open_tasks.select_related('site', 'rack', 'change_request')
            field_work = list(field_work.order_by('site__name', 'rack__name', 'pk')[:50])
        return render(request, 'netbox_change_approval/inbox.html', {
            'sections': sections,
            'set_group_url': _set_group_url(user),
            'inbox_count': sum(s['total'] for s in sections if s['counted']),
            'field_work': field_work,
            'field_work_total': field_work_total,
        })

    def post(self, request):
        # "Clear" on the Rejected section.
        if request.user.is_authenticated and request.POST.get('clear') == 'rejected':
            inbox.mark_rejections_seen(request.user)
        return redirect(reverse('plugins:netbox_change_approval:changerequest_inbox'))


class LiveRefreshView(ConditionalLoginRequiredMixin, View):
    """
    What the page's background refresh (inbox_nav.html, nbcaLive) redraws: the
    sidebar's Approval Inbox row and, with ?sig=, the Pending Approvals
    dashboard widget (None when its signature still matches). Read-only.
    """
    def get(self, request):
        from django.http import JsonResponse
        from django.template.loader import render_to_string

        if not request.user.is_authenticated:
            return JsonResponse({}, status=403)
        from ..template_content import nav_context

        path = request.GET.get('path') or ''
        data = {'nav': render_to_string(
            'netbox_change_approval/inc/inbox_nav_button.html', nav_context(request, path), request=request,
        )}
        if 'sig' in request.GET:
            from ..widgets import ApprovalsWidget

            data['sig'], data['widget'] = ApprovalsWidget().live(request, request.GET['sig'])
        response = JsonResponse(data)
        response['Cache-Control'] = 'no-store'
        return response
