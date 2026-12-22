"""Away / Stand-in page (absence.py)."""
from django.contrib import messages
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.generic import View

from utilities.views import ConditionalLoginRequiredMixin

from .. import absence, features, forms


class AwayView(ConditionalLoginRequiredMixin, View):
    """Your "away" status and stand-in (absence.py), and whom you cover for."""
    template_name = 'netbox_change_approval/away.html'

    def _render(self, request, form, current):
        return render(request, self.template_name, {
            'form': form,
            'current': current,
            'covering': absence.covering_for(request.user),
        })

    def get(self, request):
        if not request.user.is_authenticated:
            return redirect(f"{reverse('login')}?next={request.path}")
        if not features.on(features.STAND_INS):
            return render(request, self.template_name, {'turned_off': True})
        from django.utils import timezone

        current = absence.current_for(request.user)
        initial = {'starts': timezone.localdate()}
        if current is not None:
            initial = {
                'stand_in': current.stand_in,
                'starts': current.starts,
                'ends': current.ends,
                'note': current.note,
            }
        return self._render(request, forms.AwayForm(initial=initial, user=request.user), current)

    def post(self, request):
        from ..models import ApproverAbsence

        if not request.user.is_authenticated:
            return redirect(reverse('login'))
        if not features.on(features.STAND_INS):
            messages.error(request, _('Delegates are disabled.'))
            return redirect(reverse('plugins:netbox_change_approval:away'))
        if request.POST.get('clear'):
            ApproverAbsence.objects.filter(user=request.user).delete()
            messages.success(request, _('Your absence was ended. You decide your requests again.'))
            return redirect(reverse('plugins:netbox_change_approval:away'))
        form = forms.AwayForm(request.POST, user=request.user)
        if not form.is_valid():
            return self._render(request, form, absence.current_for(request.user))
        ApproverAbsence.objects.update_or_create(user=request.user, defaults=form.cleaned_data)
        messages.success(request, _('Your absence was saved. %(who)s decides requests for you while you are '
                                    'away.') % {
            'who': form.cleaned_data['stand_in'],
        })
        return redirect(reverse('plugins:netbox_change_approval:away'))
