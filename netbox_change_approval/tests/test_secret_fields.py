from django.test import TestCase
from django.urls import reverse

from users.models import Group, User
from vpn.models import IKEPolicy

from .. import gating, message_template
from ..api.serializers import ChangeRequestSerializer
from ..models import ActionChoices, StatusChoices
from .utils import fake_request


class SecretFieldTests(TestCase):
    """Shared keys are stored for applying the change, but never shown."""

    @classmethod
    def setUpTestData(cls):
        Group.objects.get_or_create(name='Change Approvers')
        cls.admin = User.objects.create(username='admin', is_superuser=True)
        cls.policy = IKEPolicy.objects.create(name='Policy', version=2, preshared_key='old-key-value')
        policy = IKEPolicy.objects.get(pk=cls.policy.pk)
        policy.preshared_key = 'new-key-value'
        submitter = User.objects.create(username='submitter')
        cls.change_request = gating.gate(policy, ActionChoices.UPDATE, fake_request(submitter))

    def test_hidden_in_page_api_webhook_and_change_log(self):
        self.client.force_login(self.admin)
        page = self.client.get(self.change_request.get_absolute_url())
        self.assertContains(page, '********')
        api = self.client.get(reverse(
            'plugins-api:netbox_change_approval-api:changerequest-detail', kwargs={'pk': self.change_request.pk},
        ))
        self.assertEqual(api.json()['diff']['preshared_key'], {'old': '********', 'new': '********'})
        for text in (
            page.content.decode(), api.content.decode(), str(ChangeRequestSerializer(self.change_request).data),
            str(self.change_request.serialize_object()),
        ):
            self.assertNotIn('key-value', text)

    def test_applied_with_the_real_value(self):
        self.change_request.apply(user=self.admin)
        self.assertEqual(self.change_request.status, StatusChoices.APPLIED)
        self.policy.refresh_from_db()
        self.assertEqual(self.policy.preshared_key, 'new-key-value')


class DefaultWebhookMessageTests(TestCase):
    def test_values_are_escaped(self):
        text = message_template.render('', {**message_template.SAMPLE, 'comment': '<b>x</b>'})
        self.assertIn('&lt;b&gt;x&lt;/b&gt;', text)
