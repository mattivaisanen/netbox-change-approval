from django.test import TestCase
from django.urls import reverse

from dcim.models import Manufacturer
from users.models import Group, User

from .. import background, gating
from ..models import ActionChoices, ChangeRequest, StatusChoices
from .utils import fake_request, seen


class SeenRevisionTests(TestCase):
    """An approval only counts for the revision the approver was shown."""

    @classmethod
    def setUpTestData(cls):
        approvers, _ = Group.objects.get_or_create(name='Change Approvers')
        cls.approver = User.objects.create(username='approver')
        cls.approver.groups.add(approvers)
        cls.submitter = User.objects.create(username='submitter')

    def setUp(self):
        vendor = Manufacturer.objects.create(name='Acme', slug='acme')
        vendor = Manufacturer.objects.get(pk=vendor.pk)
        vendor.description = 'changed'
        self.change_request = gating.gate(vendor, ActionChoices.UPDATE, fake_request(self.submitter))
        self.url = reverse(
            'plugins:netbox_change_approval:changerequest_approve', kwargs={'pk': self.change_request.pk},
        )
        self.shown = seen(self.change_request)
        self.client.force_login(self.approver)

    def _update(self):
        ChangeRequest.objects.filter(pk=self.change_request.pk).update(revision=2)

    def _status(self):
        return ChangeRequest.objects.get(pk=self.change_request.pk).status

    def test_form_and_page_carry_the_revision(self):
        self.assertContains(self.client.get(self.url), f'name="seen" value="{self.shown}"')
        self.assertContains(
            self.client.get(self.change_request.get_absolute_url()), f'{self.url}?seen={self.shown}',
        )

    def test_updated_request_is_not_approved(self):
        self._update()
        for data in ({'confirm': True, 'seen': self.shown}, {'confirm': True}):
            self.client.post(self.url, data)
            self.assertEqual(self._status(), StatusChoices.PENDING)
        # The link on a page that shows the previous revision goes back to the request.
        response = self.client.get(f'{self.url}?seen={self.shown}')
        self.assertRedirects(response, self.change_request.get_absolute_url(), fetch_redirect_response=False)

    def test_bulk_and_background_leave_updated_request_pending(self):
        self._update()
        self.client.post(reverse('plugins:netbox_change_approval:changerequest_bulk_approve'), {
            'pk': [self.change_request.pk], '_confirm': '1', 'seen': self.shown,
        })
        self.assertEqual(self._status(), StatusChoices.PENDING)

        class Job:
            user = self.approver

        outcome = background.run(
            Job, background.APPROVE, [[self.change_request.pk]], revisions={self.change_request.pk: 1},
        )
        self.assertEqual(len(outcome.failed), 1)
        self.assertEqual(self._status(), StatusChoices.PENDING)
