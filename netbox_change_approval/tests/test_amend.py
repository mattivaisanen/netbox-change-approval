from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from core.models import ObjectType
from dcim.models import Manufacturer
from users.models import Group, ObjectPermission, User

from .. import gating
from ..models import (
    ActionChoices,
    ApprovalRule,
    ChangeRequest,
    ChangeRequestApproval,
    RuleOutcomeChoices,
    StatusChoices,
)
from .utils import fake_request


class AmendOwnRequestTests(TestCase):
    """The submitter can update their own pending request by editing the
    object; everyone else is still blocked."""

    @classmethod
    def setUpTestData(cls):
        cls.approvers = Group.objects.create(name='Change Approvers')
        cls.approver = User.objects.create(username='approver')
        cls.approver.groups.add(cls.approvers)
        cls.alice = User.objects.create(username='alice')
        cls.bob = User.objects.create(username='bob')
        perm = ObjectPermission.objects.create(name='manufacturers', actions=['view', 'add', 'change', 'delete'])
        perm.object_types.set([ObjectType.objects.get_for_model(Manufacturer)])
        perm.users.set([cls.alice, cls.bob])

    def setUp(self):
        self.vendor = Manufacturer.objects.create(name='Acme', slug='acme', description='original')

    def _edit_url(self):
        return reverse('dcim:manufacturer_edit', kwargs={'pk': self.vendor.pk})

    def _post_edit(self, user, description, amend_pk=None):
        self.client.force_login(user)
        url = self._edit_url() + (f'?nbca_amend={amend_pk}' if amend_pk else '')
        return self.client.post(url, {
            'name': 'Acme', 'slug': 'acme', 'description': description, '_update': '',
        })

    def _pending_update(self, description='first try'):
        response = self._post_edit(self.alice, description)
        self.assertEqual(response.status_code, 302)
        return ChangeRequest.objects.get(object_id=self.vendor.pk, status=StatusChoices.PENDING)

    def test_submitter_update_replaces_request_and_bumps_revision(self):
        change_request = self._pending_update()
        ChangeRequestApproval.objects.create(
            change_request=change_request, user=self.approver, revision=change_request.revision,
        )

        self._post_edit(self.alice, 'second try', amend_pk=change_request.pk)

        change_request.refresh_from_db()
        self.assertEqual(change_request.status, StatusChoices.PENDING)
        self.assertEqual(change_request.revision, 2)
        self.assertEqual(change_request.diff['description'], {'old': 'original', 'new': 'second try'})
        from .. import notifications
        self.assertEqual(notifications.revision_changes(change_request),
                         [{'field': 'description', 'old': 'first try', 'new': 'second try'}])
        self.assertEqual(change_request.current_approvals().count(), 0)
        self.assertEqual(ChangeRequest.objects.filter(object_id=self.vendor.pk).count(), 1)
        self.vendor.refresh_from_db()
        self.assertEqual(self.vendor.description, 'original')

    def test_other_user_still_blocked(self):
        change_request = self._pending_update()
        self._post_edit(self.bob, 'bob was here', amend_pk=change_request.pk)
        change_request.refresh_from_db()
        self.assertEqual(change_request.revision, 1)
        self.assertEqual(change_request.diff['description']['new'], 'first try')

    def test_other_save_by_submitter_does_not_replace_request(self):
        # A save that doesn't come from the "Update request" page (no amend
        # parameter) must not overwrite what the pending edit asks for.
        change_request = self._pending_update()
        self._post_edit(self.alice, 'from somewhere else')
        change_request.refresh_from_db()
        self.assertEqual(change_request.revision, 1)
        self.assertEqual(change_request.diff['description']['new'], 'first try')
        self.vendor.refresh_from_db()
        self.assertEqual(self.vendor.description, 'original')

    def test_reverting_everything_withdraws_request(self):
        change_request = self._pending_update()
        self._post_edit(self.alice, 'original', amend_pk=change_request.pk)
        change_request.refresh_from_db()
        self.assertEqual(change_request.status, StatusChoices.RETRACTED)

    def test_edit_page_opens_with_requested_values_and_update_button(self):
        self._pending_update()
        self.client.force_login(self.alice)
        response = self.client.get(self._edit_url())
        self.assertEqual(response.status_code, 302)
        self.assertIn('nbca_amend=', response.url)
        self.assertIn('description=first+try', response.url)

        page = self.client.get(response.url)
        self.assertContains(page, 'Update Request')
        self.assertContains(page, 'first try')

    def test_other_user_edit_page_unchanged(self):
        self._pending_update()
        self.client.force_login(self.bob)
        response = self.client.get(self._edit_url())
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Update Request')

    def test_pending_create_can_be_updated(self):
        from netbox.context import current_request

        new = Manufacturer(name='Newco', slug='newco')
        request = fake_request(self.alice)
        token = current_request.set(request)
        try:
            gating.gate(new, ActionChoices.CREATE, request)
            new.save()
        finally:
            current_request.reset(token)
        change_request = ChangeRequest.objects.get(object_id=new.pk, action=ActionChoices.CREATE)

        self.client.force_login(self.alice)
        self.client.post(reverse('dcim:manufacturer_edit', kwargs={'pk': new.pk}), {
            'name': 'Newco', 'slug': 'newco', 'description': 'added later', '_update': '',
        })
        # One message, ours, instead of NetBox's "Modified ...".
        shown = [str(m) for m in self.client.get(new.get_absolute_url()).context['messages']]
        self.assertEqual(len(shown), 1, shown)
        self.assertIn('sent to the approvers again', shown[0])

        new.refresh_from_db()
        self.assertEqual(new.description, 'added later')
        change_request.refresh_from_db()
        self.assertEqual(change_request.status, StatusChoices.PENDING)
        self.assertEqual(change_request.revision, 2)
        self.assertEqual(change_request.diff.get('description'), 'added later')

    def test_request_page_offers_update_to_submitter_only(self):
        change_request = self._pending_update()
        self.client.force_login(self.alice)
        self.assertContains(self.client.get(change_request.get_absolute_url()), 'Update Request')
        self.client.force_login(self.approver)
        self.assertNotContains(self.client.get(change_request.get_absolute_url()), 'Update Request')


class AmendRoutingTests(TestCase):
    """Updating a pending new object matches the rules against its new values."""

    @classmethod
    def setUpTestData(cls):
        cls.default_group, _ = Group.objects.get_or_create(name='Change Approvers')
        cls.strict_group = Group.objects.create(name='Strict Approvers')
        cls.alice = User.objects.create(username='alice')
        cls.rule = ApprovalRule.objects.create(
            priority=1, content_type=ObjectType.objects.get_for_model(Manufacturer),
            constraint={'description': 'strict'}, outcome=RuleOutcomeChoices.REQUIRE,
            approver_group=cls.strict_group, required_approvals=2,
        )

    def _amend(self, description):
        request = fake_request(self.alice)
        self.vendor.description = description
        gating.gate(self.vendor, ActionChoices.UPDATE, request)
        self.vendor.save()
        self.change_request.refresh_from_db()

    def setUp(self):
        from netbox.context import current_request

        self.vendor = Manufacturer(name='Newco', slug='newco')
        request = fake_request(self.alice)
        token = current_request.set(request)
        self.addCleanup(current_request.reset, token)
        gating.gate(self.vendor, ActionChoices.CREATE, request)
        self.vendor.save()
        self.change_request = ChangeRequest.objects.get(object_id=self.vendor.pk)

    def test_moves_to_the_new_rules_approvers_and_back(self):
        self.assertEqual(self.change_request.approver_group, self.default_group)

        self._amend('strict')
        self.assertEqual(self.change_request.approver_group, self.strict_group)
        self.assertEqual(self.change_request.required_approvals, 2)

        self._amend('relaxed')
        self.assertEqual(self.change_request.approver_group, self.default_group)
        self.assertEqual(self.change_request.required_approvals, 1)

    def test_new_rule_can_require_a_reason(self):
        ApprovalRule.objects.filter(pk=self.rule.pk).update(require_reason=True)
        with self.assertRaises(ValidationError):
            self._amend('strict')
        self.change_request.refresh_from_db()
        self.assertEqual(self.change_request.revision, 1)
