from django.test import TestCase

from core.models import ObjectType
from dcim.models import Manufacturer
from extras.events import serialize_for_event
from extras.models import EventRule, Webhook
from users.models import Group, User

from .. import gating
from ..models import ActionChoices, ApprovalRule, ChangeRequest
from .utils import fake_request


class EventRuleOnChangeRequestTests(TestCase):
    """An Event Rule on Change Request (object created/updated) used to crash
    with SerializerNotFound: NetBox serializes the object for the event."""

    @classmethod
    def setUpTestData(cls):
        Group.objects.get_or_create(name='Change Approvers')
        cls.user = User.objects.create(username='alice')

    def test_change_request_and_rule_serialize(self):
        obj = Manufacturer.objects.create(name='V', slug='v')
        obj = Manufacturer.objects.get(pk=obj.pk)
        obj.description = 'changed'
        change_request = gating.gate(obj, ActionChoices.UPDATE, fake_request(self.user))
        data = serialize_for_event(change_request)
        self.assertEqual(data['id'], change_request.pk)
        self.assertEqual(data['submitted_by']['username'], 'alice')
        self.assertEqual(data['object_type'], 'dcim.manufacturer')
        rule = ApprovalRule.objects.create(priority=1, description='r')
        self.assertEqual(serialize_for_event(rule)['description'], 'r')

    def test_event_rule_runs_without_error(self):
        from unittest import mock

        from django.contrib.contenttypes.models import ContentType

        from extras.events import EventContext, process_event_queue

        from ..models import ChangeRequest

        webhook = Webhook.objects.create(name='hook', payload_url='http://hook.test/', http_method='POST')
        rule = EventRule.objects.create(
            name='notify', event_types=['object_created', 'object_updated'],
            action_type='webhook', action_object_type=ContentType.objects.get_for_model(Webhook),
            action_object_id=webhook.pk,
        )
        rule.object_types.set([ObjectType.objects.get_for_model(ChangeRequest)])
        obj = Manufacturer.objects.create(name='W', slug='w')
        obj = Manufacturer.objects.get(pk=obj.pk)
        obj.description = 'changed'
        change_request = gating.gate(obj, ActionChoices.UPDATE, fake_request(self.user))
        event = EventContext(
            object_type=ObjectType.objects.get_for_model(ChangeRequest), object_id=change_request.pk,
            object=change_request, event_type='object_created', snapshots=None, user=self.user,
        )
        with mock.patch('extras.event_rules.get_queue') as get_queue:
            process_event_queue([event])
        self.assertTrue(get_queue.return_value.enqueue.called)


GUIDE_BODY = '''{
  "event": {{ data.event | default(event, true) | tojson }},
  "title": {{ data.display | tojson }},
  "detail": {{ data.detail | default('', true) | tojson }},
  "link": {{ data.link | tojson }},
  "status": {{ data.status | tojson }},
  "recipients": {{ data.recipients | tojson }},
  "recipient_emails": {{ data.recipient_emails | tojson }}
}'''


class WebhookDataTests(TestCase):
    """Webhook data names who should be told and links to the request; the
    body template from docs/webhooks.md renders to valid JSON."""

    @classmethod
    def setUpTestData(cls):
        cls.approvers, _ = Group.objects.get_or_create(name='Change Approvers')
        cls.alice = User.objects.create(username='alice', email='alice@example.com')
        cls.bob = User.objects.create(username='bob', email='bob@example.com')
        cls.alice.groups.add(cls.approvers)
        cls.bob.groups.add(cls.approvers)
        cls.submitter = User.objects.create(username='sub', email='sub@example.com')

    def _request(self):
        obj = Manufacturer.objects.create(name='X', slug='x')
        obj = Manufacturer.objects.get(pk=obj.pk)
        obj.description = 'changed'
        return gating.gate(obj, ActionChoices.UPDATE, fake_request(self.submitter))

    def test_recipients_follow_status(self):
        change_request = self._request()
        data = serialize_for_event(change_request)
        self.assertEqual({p['username'] for p in data['recipients']}, {'alice', 'bob'})
        self.assertEqual(set(data['recipient_emails'].split(';')), {'alice@example.com', 'bob@example.com'})
        change_request.reject(self.alice, 'no')
        data = serialize_for_event(ChangeRequest.objects.get(pk=change_request.pk))
        self.assertEqual(data['recipient_emails'], 'sub@example.com')

    def test_link_uses_netbox_url(self):
        from django.test import override_settings

        change_request = self._request()
        config = {'netbox_change_approval': {'default_approver_group': 'Change Approvers', 'exempt_models': [],
                                             'netbox_url': 'https://netbox.example.com/'}}
        with override_settings(PLUGINS_CONFIG=config):
            data = serialize_for_event(change_request)
        self.assertEqual(data['link'], f'https://netbox.example.com{change_request.get_absolute_url()}')

    def test_guide_body_template_renders_json(self):
        import json

        from .. import notifications

        change_request = self._request()
        hook = Webhook(name='guide', payload_url='http://hook.test/', body_template=GUIDE_BODY)
        plugin_data = notifications.event_data(change_request, notifications.REJECTED, [self.submitter],
                                               detail='rejected by alice: "no"')
        body = json.loads(hook.render_body({'event': 'netbox_change_approval.rejected', 'data': plugin_data}))
        self.assertEqual(body['recipient_emails'], 'sub@example.com')
        self.assertEqual(body['detail'], 'rejected by alice: "no"')
        generic = json.loads(hook.render_body({'event': 'updated', 'data': serialize_for_event(change_request)}))
        self.assertEqual(generic['event'], 'updated')
        self.assertEqual(len(generic['recipients']), 2)


class WebhookEmailsAndCommentsTests(TestCase):
    """Sent-back and retracted requests name who should hear about them, with
    e-mail addresses, and a new comment runs "Object updated" Event Rules."""

    @classmethod
    def setUpTestData(cls):
        cls.approvers, _ = Group.objects.get_or_create(name='Change Approvers')
        cls.alice = User.objects.create(username='alice', email='alice@example.com')
        cls.alice.groups.add(cls.approvers)
        cls.submitter = User.objects.create(username='sub', email='sub@example.com')

    def _request(self, slug):
        obj = Manufacturer.objects.create(name=slug, slug=slug)
        obj = Manufacturer.objects.get(pk=obj.pk)
        obj.description = 'changed'
        return gating.gate(obj, ActionChoices.UPDATE, fake_request(self.submitter))

    def _fired(self, fire, event_type):
        return [c for c in fire.call_args_list if c.args[1] == event_type]

    def test_sent_back_lists_submitter_email(self):
        from unittest import mock

        from .. import notifications

        change_request = self._request('sb')
        with mock.patch.object(notifications, 'fire_event') as fire, self.captureOnCommitCallbacks(execute=True):
            change_request.send_back(self.alice, 'use U20')
        data = serialize_for_event(ChangeRequest.objects.get(pk=change_request.pk))
        self.assertEqual(data['recipient_emails'], 'sub@example.com')
        self.assertEqual(data['decided_by']['email'], 'alice@example.com')
        (call,) = self._fired(fire, notifications.SENT_BACK)
        self.assertEqual([u.email for u in call.args[2]], ['sub@example.com'])

    def test_retracted_tells_approvers(self):
        from unittest import mock

        from .. import notifications

        change_request = self._request('rt')
        with mock.patch.object(notifications, 'fire_event') as fire, self.captureOnCommitCallbacks(execute=True):
            change_request.retract(self.submitter)
        data = serialize_for_event(ChangeRequest.objects.get(pk=change_request.pk))
        self.assertEqual(data['recipient_emails'], 'alice@example.com')
        self.assertEqual(data['submitted_by']['email'], 'sub@example.com')
        (call,) = self._fired(fire, notifications.RETRACTED)
        self.assertEqual([u.email for u in call.args[2]], ['alice@example.com'])
        self.assertEqual(call.kwargs['actor'], self.submitter)
        plugin_data = notifications.event_data(ChangeRequest.objects.get(pk=change_request.pk),
                                               notifications.RETRACTED, call.args[2], actor=self.submitter)
        self.assertEqual(plugin_data['recipient_emails'], 'alice@example.com')
        self.assertEqual(plugin_data['by']['email'], 'sub@example.com')

    def test_comment_runs_object_updated_rules(self):
        from unittest import mock

        from .. import notifications
        from ..models import ChangeRequestComment

        change_request = self._request('cm')
        with mock.patch('extras.events.flush_events') as flush, self.captureOnCommitCallbacks(execute=True):
            comment = ChangeRequestComment.objects.create(change_request=change_request, author=self.alice,
                                                          text='why this vendor?')
            notifications.comment_added(comment)
        events = [ctx for c in flush.call_args_list for ctx in c.args[0]]
        updated = [e for e in events if e['event_type'] == 'object_updated']
        self.assertEqual(len(updated), 1)
        data = updated[0]['data']
        self.assertEqual(data['recipient_emails'], 'sub@example.com')
        self.assertEqual(data['last_comment']['text'], 'why this vendor?')
        self.assertEqual(data['last_comment']['author']['email'], 'alice@example.com')
        commented = [e for e in events if e['event_type'] == notifications.COMMENTED]
        self.assertEqual(commented[0]['data']['recipient_emails'], 'sub@example.com')

    def test_retract_to_edit_tells_approvers(self):
        """"Retract and edit" sends the request back to its own submitter:
        its webhooks used to list nobody."""
        from unittest import mock

        from .. import notifications

        change_request = self._request('re')
        with mock.patch.object(notifications, 'fire_event') as fire, self.captureOnCommitCallbacks(execute=True):
            change_request.send_back(self.submitter, '')
        data = serialize_for_event(ChangeRequest.objects.get(pk=change_request.pk))
        self.assertEqual(data['status'], 'returned')
        self.assertEqual(data['recipient_emails'], 'alice@example.com')
        (call,) = self._fired(fire, notifications.RETRACTED)
        self.assertEqual([u.email for u in call.args[2]], ['alice@example.com'])
        self.assertFalse(self._fired(fire, notifications.SENT_BACK))


class WebhookMessageTests(TestCase):
    """Webhook data has a short ready-to-send `message`: who, what happened,
    the request (with its object type) and any comment, but not the changes."""

    @classmethod
    def setUpTestData(cls):
        cls.approvers, _ = Group.objects.get_or_create(name='Change Approvers')
        cls.approver = User.objects.create(username='approver1', first_name='Ann', last_name='Approver')
        cls.approver.groups.add(cls.approvers)
        cls.submitter = User.objects.create(username='sub')

    def _request(self, slug):
        obj = Manufacturer.objects.create(name=slug, slug=slug, description='old text')
        obj = Manufacturer.objects.get(pk=obj.pk)
        obj.description = 'new text'
        return gating.gate(obj, ActionChoices.UPDATE, fake_request(self.submitter))

    def test_rejected_message(self):
        from .. import notifications

        change_request = self._request('m1')
        change_request.reject(self.approver, 'not now')
        change_request = ChangeRequest.objects.get(pk=change_request.pk)
        text = notifications.event_data(change_request, notifications.REJECTED, [self.submitter],
                                        actor=self.approver, comment='not now')['message']
        self.assertEqual(text, (
            'You have a notification in NetBox:\n\nFrom: Ann Approver\n\nChange request rejected:\n\n'
            'Update manufacturer m1\n\nComment: not now\n\n'
            f'<p><a href="{change_request.get_absolute_url()}">Open in NetBox</a></p>'
        ))
        generic = serialize_for_event(change_request)['message']
        self.assertIn('Change request rejected:', generic)
        self.assertIn('From: Ann Approver', generic)
        self.assertIn('Update manufacturer m1', generic)
        self.assertNotIn('->', generic)

    def test_pending_message_from_submitter(self):
        text = serialize_for_event(self._request('m2'))['message']
        self.assertIn('From: sub', text)
        self.assertIn('New change request:', text)

    def test_comment_message(self):
        from unittest import mock

        from .. import notifications
        from ..models import ChangeRequestComment

        change_request = self._request('m3')
        with mock.patch('extras.events.flush_events') as flush, self.captureOnCommitCallbacks(execute=True):
            comment = ChangeRequestComment.objects.create(change_request=change_request, author=self.approver,
                                                          text='why?')
            notifications.comment_added(comment)
        events = {ctx['event_type']: ctx for c in flush.call_args_list for ctx in c.args[0]}
        for event_type, title in (('object_updated', 'New comment on a change request:'),
                                  (notifications.COMMENTED, 'New comment on change request:')):
            text = events[event_type]['data']['message']
            self.assertIn(title, text)
            self.assertIn('From: Ann Approver', text)
            self.assertIn('Comment: why?', text)
            self.assertNotIn('->', text)


class WebhookMessageTemplateTests(TestCase):
    """Superusers set the message text on the Settings page."""

    @classmethod
    def setUpTestData(cls):
        Group.objects.get_or_create(name='Change Approvers')
        cls.submitter = User.objects.create(username='sub', email='sub@example.com')
        cls.admin = User.objects.create(username='admin', is_superuser=True)

    def _request(self):
        obj = Manufacturer.objects.create(name='t1', slug='t1')
        obj = Manufacturer.objects.get(pk=obj.pk)
        obj.description = 'changed'
        return gating.gate(obj, ActionChoices.UPDATE, fake_request(self.submitter))

    def test_saved_template_is_used(self):
        from django.urls import reverse

        from .. import notifications, plugin_settings

        change_request = self._request()
        self.client.force_login(self.admin)
        page = self.client.get(reverse('plugins:netbox_change_approval:settings'))
        self.assertContains(page, 'name="webhook_message"')
        data = {s.key: '' for s in plugin_settings.SETTINGS if s.kind not in ('bool',)}
        data.update({'pending_row_style': 'by_action', 'group_components_with_parent': 'on',
                     'work_sheets': 'on', 'change_sets': 'on',
                     'scheduled_approvals': 'on', 'send_back': 'on', 'comments': 'on', 'stand_ins': 'on',
                     'notifications': 'on', 'widget_drawings': 'on', 'status_changes': 'on',
                     'webhook_message': '{{ title }} #{{ id }} by {{ by }} <{{ by_email }}>\r\n{{ link }}'})
        self.client.post(reverse('plugins:netbox_change_approval:settings'), data)
        text = notifications.event_data(change_request, notifications.NEEDS_APPROVAL, [], actor=self.submitter)[
            'message'
        ]
        self.assertEqual(text, f'Change request needs your approval #{change_request.pk} by sub <sub@example.com>\n'
                               f'{change_request.get_absolute_url()}')

    def test_broken_template_refused(self):
        from django.urls import reverse

        from .. import plugin_settings

        self.client.force_login(self.admin)
        response = self.client.post(reverse('plugins:netbox_change_approval:settings'), {
            'pending_row_style': 'by_action', 'webhook_message': '{% if by %}never closed',
        })
        self.assertContains(response, 'This template has an error')
        self.assertNotIn('webhook_message', plugin_settings.saved_values())

    def test_empty_means_default(self):
        from .. import message_template, plugin_settings

        setting = plugin_settings.BY_KEY['webhook_message']
        self.assertEqual(setting.normalize(''), message_template.DEFAULT)
        self.assertEqual(setting.normalize(None), message_template.DEFAULT)
