from django.test import TestCase

from core.models import ObjectType
from dcim.models import Cable, Device, DeviceRole, DeviceType, Interface, Manufacturer, Region, Site
from users.models import User

from .. import gating
from ..models import ActionChoices, ApprovalRule, ChangeRequest
from .utils import fake_request

NORTH_CABLES = [
    {'a_terminations__device__site__region__slug': 'north'},
    {'b_terminations__device__site__region__slug': 'north'},
]


def _skipped(instance, action):
    rule = gating._first_matching_rule(instance, action)
    return rule is not None and rule.outcome == 'skip'


class SkipRuleConstraintTests(TestCase):
    """Skip approval rules with a constraint: e.g. cables in the North region skip approval."""

    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create(username='alice')
        north = Region.objects.create(name='North', slug='north')
        south = Region.objects.create(name='South', slug='south')
        site_north = Site.objects.create(name='N1', slug='n1', region=north)
        site_south = Site.objects.create(name='S1', slug='s1', region=south)
        manufacturer = Manufacturer.objects.create(name='M', slug='m')
        device_type = DeviceType.objects.create(manufacturer=manufacturer, model='T', slug='t')
        role = DeviceRole.objects.create(name='R', slug='r')
        north = Device.objects.create(name='north-sw', site=site_north, device_type=device_type, role=role)
        south = Device.objects.create(name='south-sw', site=site_south, device_type=device_type, role=role)
        cls.north_if = [Interface.objects.create(device=north, name=f'eth{i}', type='1000base-t') for i in range(4)]
        cls.south_if = [Interface.objects.create(device=south, name=f'eth{i}', type='1000base-t') for i in range(4)]
        cls.cable_ct = ObjectType.objects.get_for_model(Cable)
        ApprovalRule.objects.create(content_type=cls.cable_ct, constraint=NORTH_CABLES, outcome='skip')

    def test_new_cable_in_north_is_exempt(self):
        cable = Cable(a_terminations=[self.north_if[0]], b_terminations=[self.north_if[1]])

        self.assertIsNone(gating.gate(cable, ActionChoices.CREATE, fake_request(self.alice)))
        self.assertFalse(hasattr(cable, '_nbca_pending_create'))

    def test_new_cable_with_one_end_in_north_is_exempt(self):
        cable = Cable(a_terminations=[self.south_if[0]], b_terminations=[self.north_if[1]])

        gating.gate(cable, ActionChoices.CREATE, fake_request(self.alice))
        self.assertFalse(hasattr(cable, '_nbca_pending_create'))

    def test_new_cable_in_south_is_gated(self):
        cable = Cable(a_terminations=[self.south_if[0]], b_terminations=[self.south_if[1]])

        gating.gate(cable, ActionChoices.CREATE, fake_request(self.alice))
        self.assertTrue(hasattr(cable, '_nbca_pending_create'))

    def test_editing_existing_north_cable_is_exempt(self):
        cable = Cable(a_terminations=[self.north_if[2]], b_terminations=[self.north_if[3]])
        cable.save()  # no request: not gated
        cable = Cable.objects.get(pk=cable.pk)
        cable.label = 'patched'

        self.assertIsNone(gating.gate(cable, ActionChoices.UPDATE, fake_request(self.alice)))
        self.assertFalse(ChangeRequest.objects.filter(object_id=cable.pk).exists())

    def test_moving_cable_out_of_north_is_gated(self):
        cable = Cable(a_terminations=[self.north_if[2]], b_terminations=[self.north_if[3]])
        cable.save()
        cable = Cable.objects.get(pk=cable.pk)
        cable.a_terminations = [self.south_if[2]]
        cable.b_terminations = [self.south_if[3]]

        self.assertFalse(_skipped(cable, ActionChoices.UPDATE))

    def test_unconstrained_row_still_exempts_everything(self):
        ct = ObjectType.objects.get_for_model(Manufacturer)
        ApprovalRule.objects.create(content_type=ct, outcome='skip')

        self.assertTrue(_skipped(Manufacturer(name='X', slug='x'), ActionChoices.CREATE))
