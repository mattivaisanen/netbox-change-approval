"""Object types beyond NetBox's main base class: users, groups, permissions,
assignments, component templates, tags, ... and values that are easy to miss."""
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from core.models import ObjectType
from dcim.models import (
    Device,
    DeviceRole,
    DeviceType,
    FrontPort,
    InterfaceTemplate,
    Manufacturer,
    PortMapping,
    RearPort,
    Site,
    VirtualChassis,
)
from ipam.models import IPAddress, Service, VLANGroup
from netbox.registry import registry
from users.models import Group, ObjectPermission, User

from ..diff_display import _diff_rows
from ..discovery import NOT_GATED, is_gated_model, model_label
from ..models import ActionChoices, ChangeRequest, StatusChoices

#: Core objects with pages to change them that do not need approval; keep in
#: step with "What gets gated" in docs/usage.md.
WITHOUT_APPROVAL = NOT_GATED | {
    'core.configrevision', 'core.datafile', 'core.job',
    'extras.bookmark', 'extras.notification', 'extras.subscription', 'users.token',
}


class AllObjectsTest(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.approver = User.objects.create(username='approver', is_superuser=True)
        cls.alice = User.objects.create_user(username='alice', password='Old-password-1')
        everything = ObjectPermission.objects.create(name='all', actions=['view', 'add', 'change', 'delete'])
        everything.object_types.set(ObjectType.objects.all())
        everything.users.set([cls.alice])
        cls.site = Site.objects.create(name='S1', slug='s1')
        manufacturer = Manufacturer.objects.create(name='M1', slug='m1')
        cls.device_type = DeviceType.objects.create(manufacturer=manufacturer, model='Box', slug='box')
        cls.device = Device.objects.create(
            name='panel1', site=cls.site, device_type=cls.device_type,
            role=DeviceRole.objects.create(name='R1', slug='r1'),
        )

    def setUp(self):
        self.client.force_login(self.alice)
        self.api = APIClient()
        self.api.force_login(self.alice)

    def _request(self, model, action, **kwargs):
        return ChangeRequest.objects.get(
            content_type=ObjectType.objects.get_for_model(model), action=action,
            status=StatusChoices.PENDING, **kwargs,
        )

    def _post(self, url, data, **kwargs):
        response = self.client.post(url, data, **kwargs)
        self.assertEqual(response.status_code, 302, response.context and response.context['form'].errors)

    def test_every_object_with_pages_is_covered_or_listed(self):
        reverse('home')  # loads every app's views
        missing = set()
        for app_label, models in registry['views'].items():
            for model_name, views in models.items():
                object_type = ObjectType.objects.filter(app_label=app_label, model=model_name).first()
                model = object_type.model_class() if object_type else None
                names = {view['name'] for view in views}
                if model is None or model._meta.proxy or not names & {'add', 'edit', 'delete'}:
                    continue
                if model._meta.app_label.startswith('netbox_') or is_gated_model(model):
                    continue
                missing.add(model_label(model))
        self.assertEqual(missing - WITHOUT_APPROVAL, set())

    def test_new_group_has_no_members_or_permissions_until_approved(self):
        permission = ObjectPermission.objects.get(name='all')
        self._post(reverse('users:group_add'), {
            'name': 'Admins', 'users': [self.alice.pk], 'object_permissions': [permission.pk],
        })
        group = Group.objects.get(name='Admins')
        self.assertFalse(group.users.exists() or group.object_permissions.exists())

        # Editing the pending group doesn't get around it.
        self._post(reverse('users:group_edit', args=[group.pk]), {
            'name': 'Admins 2', 'users': [self.alice.pk], 'object_permissions': [permission.pk],
        })
        self.assertFalse(group.users.exists() or group.object_permissions.exists())

        self._request(Group, ActionChoices.CREATE).apply(self.approver)
        self.assertEqual(list(group.users.all()), [self.alice])
        self.assertEqual(list(group.object_permissions.all()), [permission])

    def test_group_members_and_delete_need_approval(self):
        group = Group.objects.create(name='Operators')
        self._post(reverse('users:group_edit', args=[group.pk]), {'name': 'Operators', 'users': [self.alice.pk]})
        self.assertFalse(group.users.exists())
        self._request(Group, ActionChoices.UPDATE).apply(self.approver)
        self.assertEqual(list(group.users.all()), [self.alice])

        self._post(reverse('users:group_delete', args=[group.pk]), {'confirm': True})
        self.assertTrue(Group.objects.filter(pk=group.pk).exists())
        self._request(Group, ActionChoices.DELETE).apply(self.approver)
        self.assertFalse(Group.objects.filter(pk=group.pk).exists())

    def test_new_permission_is_disabled_until_approved(self):
        response = self.api.post(reverse('users-api:objectpermission-list'), {
            'name': 'Skip', 'object_types': ['dcim.site'], 'actions': ['bypass_approval'], 'users': [self.alice.pk],
        }, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        permission = ObjectPermission.objects.get(name='Skip')
        self.assertFalse(permission.enabled)
        self._request(ObjectPermission, ActionChoices.CREATE).apply(self.approver)
        permission.refresh_from_db()
        self.assertTrue(permission.enabled)

    def test_new_user_is_inactive_until_approved(self):
        password = 'New-password-1'
        self._post(reverse('users:user_add'), {
            'username': 'bob', 'password': password, 'confirm_password': password, 'is_active': True,
        })
        bob = User.objects.get(username='bob')
        self.assertFalse(bob.is_active)
        request = self._request(User, ActionChoices.CREATE)
        self.assertNotIn(password, str(request.diff))
        request.apply(self.approver)
        bob.refresh_from_db()
        self.assertTrue(bob.is_active and bob.check_password(password))

    def test_password_of_someone_else_is_held_and_stored_hashed(self):
        bob = User.objects.create_user(username='bob', password='Old-password-1')
        password = 'New-password-1'
        url = reverse('users-api:user-detail', args=[bob.pk])
        response = self.api.patch(url, {'email': 'bob@example.com', 'password': password}, format='json')
        self.assertEqual(response.status_code, 202, response.content)
        bob.refresh_from_db()
        self.assertTrue(bob.check_password('Old-password-1'))
        request = self._request(User, ActionChoices.UPDATE)
        self.assertNotIn(password, str(request.diff))
        request.apply(self.approver)
        bob.refresh_from_db()
        self.assertEqual(bob.email, 'bob@example.com')
        self.assertTrue(bob.check_password(password))

    def test_login_and_own_password_need_no_approval(self):
        self.client.logout()
        self.client.post(reverse('login'), {'username': 'alice', 'password': 'Old-password-1'})
        self.alice.refresh_from_db()
        self.assertIsNotNone(self.alice.last_login)
        self._post(reverse('account:change_password'), {
            'old_password': 'Old-password-1', 'new_password1': 'New-password-1', 'new_password2': 'New-password-1',
        })
        self.alice.refresh_from_db()
        self.assertTrue(self.alice.check_password('New-password-1'))
        self.assertFalse(ChangeRequest.objects.exists())

    def test_form_with_errors_submits_nothing(self):
        response = self.client.post(reverse('users:user_edit', args=[self.alice.pk]), {
            'username': 'alice', 'email': 'new@example.com', 'is_active': True,
            'password': 'New-password-1', 'confirm_password': 'something else',
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(ChangeRequest.objects.exists())

    def test_ip_address_change_within_its_network(self):
        address = IPAddress.objects.create(address='192.0.2.1/24')
        url = reverse('ipam-api:ipaddress-detail', args=[address.pk])
        self.assertEqual(self.api.patch(url, {'address': '192.0.2.4/24'}, format='json').status_code, 202)
        address.refresh_from_db()
        self.assertEqual(str(address.address), '192.0.2.1/24')

    def test_vlan_group_ranges(self):
        url = reverse('ipam-api:vlangroup-list')
        response = self.api.post(url, {'name': 'G1', 'slug': 'g1', 'vid_ranges': [[10, 19]]}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self._request(VLANGroup, ActionChoices.CREATE).apply(self.approver)
        group = VLANGroup.objects.get(slug='g1')
        url = reverse('ipam-api:vlangroup-detail', args=[group.pk])
        self.assertEqual(self.api.patch(url, {'vid_ranges': [[10, 29], [40, 40]]}, format='json').status_code, 202)
        request = self._request(VLANGroup, ActionChoices.UPDATE)
        row = next(row for row in _diff_rows(request) if row['field'] == 'vid_ranges')
        self.assertEqual((row['old'], row['new']), ('10-19', '10-29, 40'))
        request.apply(self.approver)
        group.refresh_from_db()
        self.assertEqual([(r.lower, r.upper) for r in group.vid_ranges], [(10, 30), (40, 41)])

    def test_service_and_virtual_chassis(self):
        service = Service.objects.create(parent=self.device, name='web', port_mappings=['tcp/80'])
        self.assertEqual(self.api.delete(reverse('ipam-api:service-detail', args=[service.pk])).status_code, 202)

        chassis = VirtualChassis.objects.create(name='VC1')
        Device.objects.filter(pk=self.device.pk).update(virtual_chassis=chassis, vc_position=1)
        VirtualChassis.objects.filter(pk=chassis.pk).update(master=self.device)
        url = reverse('dcim-api:virtualchassis-detail', args=[chassis.pk])
        self.assertEqual(self.api.delete(url).status_code, 202)
        self._request(VirtualChassis, ActionChoices.DELETE).apply(self.approver)
        self.assertFalse(VirtualChassis.objects.exists())

    def test_rear_ports_of_a_front_port(self):
        rear = [RearPort.objects.create(device=self.device, name=f'Rear {i}', type='8p8c') for i in (1, 2)]
        front = FrontPort.objects.create(device=self.device, name='Front 1', type='8p8c')
        PortMapping.objects.create(front_port=front, rear_port=rear[0], front_port_position=1, rear_port_position=1)
        self._post(reverse('dcim:frontport_edit', args=[front.pk]), {
            'device': self.device.pk, 'name': 'Front 1', 'type': '8p8c', 'positions': 1,
            'rear_ports': [f'{rear[1].pk}:1'],
        })
        self.assertEqual(front.mappings.get().rear_port, rear[0])
        request = self._request(FrontPort, ActionChoices.UPDATE)
        self.assertEqual(_diff_rows(request)[0]['new'], ['1: Rear 2 (1)'])
        request.apply(self.approver)
        self.assertEqual(front.mappings.get().rear_port, rear[1])

    def test_component_template_joins_its_new_device_type(self):
        url = reverse('dcim-api:interfacetemplate-list')
        data = {'device_type': self.device_type.pk, 'name': 'eth0', 'type': '1000base-t'}
        self.assertEqual(self.api.post(url, data, format='json').status_code, 201)
        request = self._request(InterfaceTemplate, ActionChoices.CREATE)
        # It has no page of its own; the request's page still works.
        self.client.force_login(self.approver)
        self.assertEqual(self.client.get(request.get_absolute_url()).status_code, 200)

        response = self.api.post(reverse('dcim-api:devicetype-list'), {
            'manufacturer': self.device_type.manufacturer_id, 'model': 'New', 'slug': 'new',
        }, format='json')
        self.api.post(url, {**data, 'device_type': response.data['id']}, format='json')
        parent = self._request(DeviceType, ActionChoices.CREATE)
        self.assertEqual(ChangeRequest.objects.filter(content_type=request.content_type).count(), 1)
        parent.reject(self.approver, 'no')
        self.assertFalse(DeviceType.objects.filter(slug='new').exists())
