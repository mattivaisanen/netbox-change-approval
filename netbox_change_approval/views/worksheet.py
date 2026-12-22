"""Printable work sheet of field work (worksheet.py)."""
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.generic import View

from utilities.views import ConditionalLoginRequiredMixin

from .. import permissions
from ..models import ChangeRequest, StatusChoices


def _from_id(source, value):
    """The object with this id from the address or a form, or None (also for
    an id that isn't a number). `source`: a model or a queryset."""
    if not (value or '').isdecimal():
        return None
    return getattr(source, 'objects', source).filter(pk=value).first()


class WorkSheetView(ConditionalLoginRequiredMixin, View):
    """Field work sheet (worksheet.py): physical jobs from applied requests,
    per site and rack, to tick off on site."""
    template_name = 'netbox_change_approval/worksheet.html'

    def get(self, request):
        from dcim.models import Rack, Site

        from ..models import WorkTask
        from ..worksheet import open_tasks

        if not request.user.is_authenticated:
            return redirect(f"{reverse('login')}?next={request.path}")
        # Only jobs from requests this user may see (object view permissions).
        visible = permissions.visible_change_requests(request.user, ChangeRequest.objects.all())
        tasks = open_tasks().filter(change_request__in=visible)
        site = _from_id(Site, request.GET.get('site'))
        rack = _from_id(Rack, request.GET.get('rack'))
        done = WorkTask.objects.filter(
            change_request__status=StatusChoices.APPLIED, done_at__isnull=False, change_request__in=visible,
        )
        if site is not None:
            tasks, done = tasks.filter(site=site), done.filter(site=site)
        if rack is not None:
            tasks, done = tasks.filter(rack=rack), done.filter(rack=rack)
        related = ('site', 'rack', 'change_request', 'done_by')
        groups = {}
        for task in tasks.select_related(*related).order_by('site__name', 'rack__name', 'pk'):
            groups.setdefault((task.site, task.rack), []).append(task)
        return render(request, self.template_name, {
            'groups': [{'site': key[0], 'rack': key[1], 'tasks': value} for key, value in groups.items()],
            'done': done.select_related(*related).order_by('-done_at')[:20],
            'site': site,
            'rack': rack,
            'open_count': tasks.count(),
        })

    def post(self, request):
        from django.utils import timezone

        from ..models import WorkTask

        if not request.user.is_authenticated:
            return redirect(reverse('login'))
        visible = permissions.visible_change_requests(request.user, ChangeRequest.objects.all())
        task = _from_id(WorkTask.objects.filter(change_request__in=visible), request.POST.get('task'))
        if task is not None:
            if request.POST.get('undo'):
                task.done_by, task.done_at, task.done_by_name = None, None, ''
            else:
                task.done_by, task.done_at = request.user, timezone.now()
            task.save(update_fields=['done_by', 'done_at'])
        if request.POST.get('back') == 'inbox':
            # No #anchor: the page keeps its scroll position (inc/confirm_modal.html).
            return redirect(reverse('plugins:netbox_change_approval:changerequest_inbox'))
        url = reverse('plugins:netbox_change_approval:worksheet')
        query = request.POST.get('query', '')
        return redirect(f'{url}?{query}' if query else url)
