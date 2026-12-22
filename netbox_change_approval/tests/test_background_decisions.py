"""
Big approvals and rejections run as NetBox background jobs (background.py).

Tests can't run the RQ worker, so they start the job like the web page does
and then run it the way the worker would (DecisionJob.handle).
"""
import uuid

from django.test import TestCase
from django.urls import reverse

from core.choices import JobStatusChoices
from core.models import Job
from dcim.models import Manufacturer
from users.models import Group, User

from .. import background, gating
from ..models import ActionChoices, ChangeRequest, PluginSetting, StatusChoices
from .utils import fake_request, seen


def run_job(job):
    """Run a queued decision job as the worker would."""
    job.refresh_from_db()
    kwargs = _job_kwargs.pop(job.pk)
    background.DecisionJob.handle(job, **kwargs)
    job.refresh_from_db()
    return job


_job_kwargs = {}


class _QueueRecorder:
    """Stands in for DecisionJob.enqueue: creates the Job row like NetBox
    does and remembers the arguments the worker would get."""

    def __call__(self, **kwargs):
        name, user = kwargs.pop('name'), kwargs.pop('user')
        job = Job.objects.create(
            name=name, user=user, status=JobStatusChoices.STATUS_PENDING, job_id=uuid.uuid4(),
        )
        _job_kwargs[job.pk] = kwargs
        return job


class BackgroundDecisionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.approvers = Group.objects.create(name='Change Approvers')
        cls.alice = User.objects.create(username='alice')
        cls.approver = User.objects.create(username='approver')
        cls.approver.groups.add(cls.approvers)

    def setUp(self):
        original = background.DecisionJob.enqueue
        background.DecisionJob.enqueue = _QueueRecorder()
        self.addCleanup(setattr, background.DecisionJob, 'enqueue', original)
        PluginSetting.objects.update_or_create(key='background_threshold', defaults={'value': 2})
        self.requests = []
        for n in range(3):
            obj = Manufacturer.objects.create(name=f'Vendor {n}', slug=f'vendor-{n}')
            obj = Manufacturer.objects.get(pk=obj.pk)
            obj.description = f'new {n}'
            self.requests.append(gating.gate(obj, ActionChoices.UPDATE, fake_request(self.alice)))

    def _bulk(self, decision, pks, **extra):
        self.client.force_login(self.approver)
        url = reverse(f'plugins:netbox_change_approval:changerequest_bulk_{decision}')
        return self.client.post(url, {
            'pk': pks, '_confirm': '1', 'seen': seen(*self.requests), **extra,
        })

    def test_small_decision_stays_inline(self):
        self._bulk('approve', [self.requests[0].pk])
        self.assertEqual(ChangeRequest.objects.get(pk=self.requests[0].pk).status, StatusChoices.APPLIED)
        self.assertFalse(Job.objects.exists())

    def test_big_bulk_approval_runs_as_job(self):
        pks = [cr.pk for cr in self.requests]
        self._bulk('approve', pks)

        # Queued, nothing decided yet; the requests point at the job.
        job = Job.objects.get()
        self.assertTrue(job.name.startswith(background.JOB_NAME_PREFIX))
        self.assertIsNone(job.object_type)
        self.assertEqual(job.data, {'decision': 'approve', 'count': 3})
        self.assertEqual(set(ChangeRequest.objects.values_list('decision_job_id', flat=True)), {job.pk})
        self.assertEqual(ChangeRequest.objects.filter(status=StatusChoices.PENDING).count(), 3)

        job = run_job(job)
        self.assertEqual(job.status, JobStatusChoices.STATUS_COMPLETED)
        self.assertEqual(job.data['done'], 3)
        self.assertEqual(ChangeRequest.objects.filter(status=StatusChoices.APPLIED).count(), 3)
        self.assertEqual(Manufacturer.objects.get(slug='vendor-2').description, 'new 2')

    def test_big_bulk_rejection_runs_as_job(self):
        self._bulk('reject', [cr.pk for cr in self.requests], comment='Not now')
        job = run_job(Job.objects.get())
        self.assertEqual(job.status, JobStatusChoices.STATUS_COMPLETED)
        rejected = ChangeRequest.objects.filter(status=StatusChoices.REJECTED)
        self.assertEqual(rejected.count(), 3)
        self.assertEqual(set(rejected.values_list('decision_comment', flat=True)), {'Not now'})

    def test_request_page_shows_progress_and_blocks_decisions(self):
        self._bulk('approve', [cr.pk for cr in self.requests])
        change_request = self.requests[0]

        page = self.client.get(change_request.get_absolute_url())
        self.assertContains(page, 'Changes being approved in the background: 3.')
        self.assertNotContains(page, reverse(
            'plugins:netbox_change_approval:changerequest_reject', kwargs={'pk': change_request.pk},
        ))

        # Deciding by hand meanwhile is refused.
        url = reverse('plugins:netbox_change_approval:changerequest_reject', kwargs={'pk': change_request.pk})
        self.client.post(url, {'comment': 'no', 'confirm': True})
        self.assertEqual(ChangeRequest.objects.get(pk=change_request.pk).status, StatusChoices.PENDING)

        # A second bulk decision skips them instead of starting a second job.
        self._bulk('reject', [cr.pk for cr in self.requests], comment='no')
        self.assertEqual(Job.objects.count(), 1)

    def test_deleted_job_unlocks_requests(self):
        self._bulk('approve', [cr.pk for cr in self.requests])
        Job.objects.all().delete()
        self.assertFalse(background.busy_pks([cr.pk for cr in self.requests]))

    def test_conflict_leaves_unit_pending_and_shows_why(self):
        Manufacturer.objects.filter(slug='vendor-0').update(description='changed meanwhile')
        self._bulk('approve', [cr.pk for cr in self.requests])
        job = run_job(Job.objects.get())

        # The others went ahead; the conflicting one stays pending.
        self.assertEqual(job.status, JobStatusChoices.STATUS_COMPLETED)
        self.assertEqual(ChangeRequest.objects.get(pk=self.requests[0].pk).status, StatusChoices.PENDING)
        self.assertEqual(ChangeRequest.objects.filter(status=StatusChoices.APPLIED).count(), 2)
        page = self.client.get(self.requests[0].get_absolute_url())
        self.assertContains(page, 'The background approval failed.')
        other = self.client.get(self.requests[1].get_absolute_url())
        self.assertNotContains(other, 'background approval failed')

    def test_job_fails_when_nothing_could_be_decided(self):
        self._bulk('approve', [cr.pk for cr in self.requests])
        Manufacturer.objects.update(description='changed meanwhile')
        job = run_job(Job.objects.get())
        self.assertEqual(job.status, JobStatusChoices.STATUS_FAILED)
        self.assertEqual(ChangeRequest.objects.filter(status=StatusChoices.PENDING).count(), 3)

    def test_turned_off_runs_inline(self):
        PluginSetting.objects.update_or_create(key='background_threshold', defaults={'value': None})
        self._bulk('approve', [cr.pk for cr in self.requests])
        self.assertFalse(Job.objects.exists())
        self.assertEqual(ChangeRequest.objects.filter(status=StatusChoices.APPLIED).count(), 3)


class BackgroundBatchTests(TestCase):
    """A bulk batch decided from one request's page."""

    @classmethod
    def setUpTestData(cls):
        cls.approvers = Group.objects.create(name='Change Approvers')
        cls.alice = User.objects.create(username='alice')
        cls.approver = User.objects.create(username='approver')
        cls.approver.groups.add(cls.approvers)

    def setUp(self):
        original = background.DecisionJob.enqueue
        background.DecisionJob.enqueue = _QueueRecorder()
        self.addCleanup(setattr, background.DecisionJob, 'enqueue', original)
        PluginSetting.objects.update_or_create(key='background_threshold', defaults={'value': 2})
        for n in range(2):
            obj = Manufacturer.objects.create(name=f'Vendor {n}', slug=f'vendor-{n}')
            obj = Manufacturer.objects.get(pk=obj.pk)
            obj.description = f'new {n}'
            gating.gate(obj, ActionChoices.UPDATE, fake_request(self.alice))
        ChangeRequest.objects.update(batch_id='00000000-0000-0000-0000-000000000001')

    def test_batch_approval_from_request_page_is_all_or_nothing(self):
        first = ChangeRequest.objects.order_by('pk').first()
        self.client.force_login(self.approver)
        url = reverse('plugins:netbox_change_approval:changerequest_approve', kwargs={'pk': first.pk})
        response = self.client.post(url, {'confirm': True, 'seen': seen(*ChangeRequest.objects.all())})
        self.assertRedirects(response, first.get_absolute_url(), fetch_redirect_response=False)

        Manufacturer.objects.filter(slug='vendor-1').update(description='changed meanwhile')
        job = run_job(Job.objects.get())
        self.assertEqual(job.status, JobStatusChoices.STATUS_FAILED)
        # One conflict keeps the whole batch pending, as in the browser.
        self.assertEqual(ChangeRequest.objects.filter(status=StatusChoices.PENDING).count(), 2)
        self.assertEqual(Manufacturer.objects.get(slug='vendor-0').description, '')


class BackgroundRemovalTests(TestCase):
    def test_prepare_uninstall_finds_queued_decision_jobs(self):
        from ..management.commands.prepare_change_approval_uninstall import _queued_jobs

        job = Job.objects.create(
            name=background.JOB_NAME_PREFIX + 'approve 40 changes', status=JobStatusChoices.STATUS_PENDING,
            job_id=uuid.uuid4(),
        )
        self.assertIn(job, _queued_jobs())
