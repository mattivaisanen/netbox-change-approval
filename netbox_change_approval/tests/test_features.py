"""On/off switches for optional features (features.py)."""
from datetime import timedelta

from django.contrib.contenttypes.models import ContentType
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from dcim.models import Manufacturer
from extras.models import Notification
from users.models import Group, User

from .. import features, gating, permissions, plugin_settings
from ..models import (
    ActionChoices,
    ApprovalRule,
    ApproverAbsence,
    ChangeRequest,
    ChangeRequestComment,
    RuleOutcomeChoices,
    StatusChoices,
)
from .utils import fake_request, seen


class FeatureSwitchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.approvers, _ = Group.objects.get_or_create(name='Change Approvers')
        cls.approver = User.objects.create(username='approver')
        cls.approver.groups.add(cls.approvers)
        cls.bob = User.objects.create(username='bob')
        cls.submitter = User.objects.create(username='submitter')

    def _request(self, name='Vendor'):
        obj = Manufacturer.objects.create(name=name, slug=name.lower())
        obj = Manufacturer.objects.get(pk=obj.pk)
        obj.description = 'changed'
        return gating.gate(obj, ActionChoices.UPDATE, fake_request(self.submitter))

    def _off(self, key):
        plugin_settings.save(key, False)
        self.assertFalse(features.on(key))

    def _url(self, name, change_request):
        return reverse(f'plugins:netbox_change_approval:changerequest_{name}', kwargs={'pk': change_request.pk})

    def test_all_on_by_default(self):
        for key in features.ALL:
            self.assertTrue(features.on(key), key)
            self.assertIn(key, plugin_settings.BY_KEY)

    def test_scheduled_approvals_off(self):
        change_request = self._request()
        self._off(features.SCHEDULED_APPROVALS)
        self.client.force_login(self.approver)
        page = self.client.get(self._url('approve', change_request))
        self.assertNotContains(page, 'name="apply_at"')

        # A page opened before it was turned off: nothing happens.
        when = timezone.localtime(timezone.now() + timedelta(hours=2)).strftime('%Y-%m-%dT%H:%M')
        self.client.post(self._url('approve', change_request), {
            'confirm': True, 'apply_at': when, 'seen': seen(change_request),
        })
        change_request.refresh_from_db()
        self.assertEqual(change_request.status, StatusChoices.PENDING)
        self.assertIsNone(change_request.scheduled_for)
        self.assertFalse(change_request.current_approvals().exists())

        self.client.post(self._url('approve', change_request), {'confirm': True, 'seen': seen(change_request)})
        change_request.refresh_from_db()
        self.assertEqual(change_request.status, StatusChoices.APPLIED)

    def test_send_back_off(self):
        change_request = self._request()
        self.client.force_login(self.approver)
        self.assertContains(self.client.get(change_request.get_absolute_url()), self._url('sendback', change_request))
        self._off(features.SEND_BACK)
        page = self.client.get(change_request.get_absolute_url())
        self.assertNotContains(page, self._url('sendback', change_request))
        self.client.post(self._url('sendback', change_request), {'confirm': True, 'comment': 'fix it'})
        change_request.refresh_from_db()
        self.assertEqual(change_request.status, StatusChoices.PENDING)
        self.assertNotContains(
            self.client.get(reverse('plugins:netbox_change_approval:changerequest_inbox')),
            self._url('sendback', change_request),
        )

    def test_comments_off(self):
        change_request = self._request()
        ChangeRequestComment.objects.create(change_request=change_request, author=self.approver, text='earlier note')
        self._off(features.COMMENTS)
        self.client.force_login(self.approver)
        page = self.client.get(change_request.get_absolute_url())
        self.assertContains(page, 'earlier note')
        self.assertNotContains(page, self._url('comment', change_request))
        self.client.post(self._url('comment', change_request), {'text': 'new'})
        self.assertEqual(ChangeRequestComment.objects.count(), 1)

    def test_comment_card_hidden_when_off_and_empty(self):
        change_request = self._request()
        self._off(features.COMMENTS)
        self.client.force_login(self.approver)
        self.assertNotContains(self.client.get(change_request.get_absolute_url()), 'id="comments"')

    def test_stand_ins_off(self):
        change_request = self._request()
        today = timezone.localdate()
        ApproverAbsence.objects.create(user=self.approver, stand_in=self.bob, starts=today)
        self.assertTrue(permissions.can_decide(self.bob, change_request))
        self._off(features.STAND_INS)
        self.assertFalse(permissions.can_decide(self.bob, change_request))

        self.client.force_login(self.approver)
        url = reverse('plugins:netbox_change_approval:away')
        page = self.client.get(url)
        self.assertContains(page, 'Stand-ins are turned off')
        self.assertNotContains(page, 'name="stand_in"')
        self.client.post(url, {'clear': '1'})
        self.assertTrue(ApproverAbsence.objects.exists())

    def test_notifications_off(self):
        self._off(features.NOTIFICATIONS)
        with self.captureOnCommitCallbacks(execute=True):
            change_request = self._request()
        self.assertFalse(Notification.objects.filter(
            object_type=ContentType.objects.get_for_model(ChangeRequest), object_id=change_request.pk,
        ).exists())

    def test_notifications_on(self):
        with self.captureOnCommitCallbacks(execute=True):
            change_request = self._request()
        self.assertTrue(Notification.objects.filter(
            user=self.approver, object_type=ContentType.objects.get_for_model(ChangeRequest),
            object_id=change_request.pk,
        ).exists())

    def test_widget_drawings_off(self):
        from ..widgets import REQUESTER_IDLE_LINES, ApprovalsWidget

        self._off(features.WIDGET_DRAWINGS)
        request = RequestFactory().get('/')
        request.user = self.submitter
        html = ApprovalsWidget().render(request)
        self.assertIn('nbca-idle', html)
        self.assertNotIn('<svg', html.split('nbca-idle">', 1)[1])
        self.assertTrue(any(line in html for line in REQUESTER_IDLE_LINES))


class StatusChangeTests(TestCase):
    """Edits that change only the status skip approval (features.STATUS_CHANGES)."""

    @classmethod
    def setUpTestData(cls):
        from dcim.models import Site

        Group.objects.get_or_create(name='Change Approvers')
        cls.submitter = User.objects.create(username='submitter')
        cls.site_model = Site

    def _site(self):
        site = self.site_model.objects.create(name='S1', slug='s1', status='planned')
        return self.site_model.objects.get(pk=site.pk)

    def test_status_only_applies_at_once(self):
        site = self._site()
        site.status = 'active'
        self.assertIsNone(gating.gate(site, ActionChoices.UPDATE, fake_request(self.submitter)))
        self.assertFalse(ChangeRequest.objects.exists())

    def test_status_with_other_fields_needs_approval(self):
        site = self._site()
        site.status = 'active'
        site.description = 'live'
        change_request = gating.gate(site, ActionChoices.UPDATE, fake_request(self.submitter))
        self.assertEqual(change_request.status, StatusChoices.PENDING)

    def test_status_change_needs_approval_when_off(self):
        plugin_settings.save(features.STATUS_CHANGES, False)
        site = self._site()
        site.status = 'active'
        change_request = gating.gate(site, ActionChoices.UPDATE, fake_request(self.submitter))
        self.assertEqual(change_request.status, StatusChoices.PENDING)

    def test_needs_approval_rule_wins(self):
        ApprovalRule.objects.create(priority=1, outcome=RuleOutcomeChoices.REQUIRE, constraint={'status': 'planned'})
        site = self._site()
        site.status = 'active'
        change_request = gating.gate(site, ActionChoices.UPDATE, fake_request(self.submitter))
        self.assertEqual(change_request.status, StatusChoices.PENDING)

    def test_status_only_through_edit_form(self):
        """NetBox's own edit form, as a user without bypass permission."""
        from core.models import ObjectType
        from users.models import ObjectPermission

        perm = ObjectPermission.objects.create(name='sites', actions=['view', 'change'])
        perm.object_types.set([ObjectType.objects.get_for_model(self.site_model)])
        perm.users.set([self.submitter])
        site = self._site()
        self.client.force_login(self.submitter)
        response = self.client.post(reverse('dcim:site_edit', kwargs={'pk': site.pk}), {
            'name': 'S1', 'slug': 's1', 'status': 'active', '_update': '',
        })
        self.assertEqual(response.status_code, 302)
        site.refresh_from_db()
        self.assertEqual(site.status, 'active')
        self.assertFalse(ChangeRequest.objects.exists())
