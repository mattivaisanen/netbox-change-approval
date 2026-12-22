from django.test import TestCase
from django.urls import reverse

from users.models import User


class ListButtonTests(TestCase):
    """The lists offer only the buttons that have a page behind them."""

    def _buttons(self, name):
        self.client.force_login(User.objects.create(username='admin', is_superuser=True))
        response = self.client.get(reverse(f'plugins:netbox_change_approval:{name}'))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'href="None"')
        self.assertNotContains(response, 'formaction="None"')
        return [action.name for action in response.context['actions']]

    def test_change_requests(self):
        self.assertEqual(self._buttons('changerequest_all'), ['export'])

    def test_approval_rules(self):
        self.assertEqual(self._buttons('approvalrule_list'), ['add', 'export', 'bulk_delete'])
