"""
Big approvals and rejections as NetBox background jobs.

Approving or rejecting many changes at once (a big bulk batch, or many
requests ticked on the Approvals list) can take longer than a web request is
allowed to run. Past a size set on the Settings page ("Background jobs",
default 20 changes), the decision is handed to NetBox's background worker
instead, the same one that runs scripts and webhooks:

- The request page shows the job's state while it waits and runs, and
  reloads itself when it is done. Nobody can decide, retract or send back a
  request while a job is deciding it.
- Each unit (one request, or one bulk batch) is still all or nothing, exactly
  as when decided in the browser: if one change in a batch can't be applied,
  nothing in that batch is, and its requests stay pending.
- The job's log (Operations > Jobs) lists what was applied, rejected or left
  pending and why, and NetBox notifies the approver when it finishes.

Jobs are not attached to change requests in NetBox's job table (only the
request remembers its job's number), so NetBox's own pages keep working
after the plugin is removed. A job whose worker never picks it up doesn't
lock a request for good either: once the job is deleted, or ends in any way,
the request can be decided again.
"""
import logging

from django.core.exceptions import FieldDoesNotExist, ValidationError
from django.db import transaction
from django.utils.dateparse import parse_datetime
from django.utils.translation import gettext as _

from .exceptions import AlreadyDecided, ChangeConflict, CreatedObjectInUse
from .models import ChangeRequest, StatusChoices
from .plugin_settings import get_setting

logger = logging.getLogger('netbox_change_approval.background')

#: Every decision job's name starts with this, so prepare_uninstall can find
#: queued ones although they aren't attached to any object.
JOB_NAME_PREFIX = 'Change approval: '

#: Default for the "Background jobs" setting.
DEFAULT_THRESHOLD = 20

APPROVE = 'approve'
REJECT = 'reject'


class Busy(Exception):
    """A request is being decided by a background job already."""


# ---- When to use a job -------------------------------------------------------

def threshold():
    """Decisions covering at least this many changes run in the background;
    None means never."""
    value = get_setting('background_threshold', DEFAULT_THRESHOLD)
    try:
        value = int(value) if value else None
    except (TypeError, ValueError):
        return DEFAULT_THRESHOLD
    return value if value and value > 0 else None


def use_for(count):
    limit = threshold()
    return limit is not None and count >= limit


# ---- Job state ---------------------------------------------------------------

def _active_statuses():
    from core.choices import JobStatusChoices

    return JobStatusChoices.ENQUEUED_STATE_CHOICES


def job_for(change_request):
    """The background job that last decided (or is deciding) this request,
    or None if there was none or NetBox has deleted it since."""
    if not change_request.decision_job_id:
        return None
    from core.models import Job

    return Job.objects.filter(pk=change_request.decision_job_id).first()


def is_active(job):
    return job is not None and job.status in _active_statuses()


def problem(change_request, job):
    """Why the last background decision left this still-pending request as
    it was, as a list of lines, or [] if there is nothing to say (job still
    running, request decided or changed since)."""
    if job is None or is_active(job) or change_request.status != StatusChoices.PENDING:
        return []
    if job.completed and change_request.last_updated and change_request.last_updated > job.completed:
        return []  # Resubmitted or otherwise changed after the job.
    data = job.data if isinstance(job.data, dict) else {}
    lines = [
        failure.get('error', '') for failure in data.get('failures') or []
        if change_request.pk in (failure.get('pks') or [])
    ]
    if lines:
        return lines
    if job.status == 'errored':
        # Stopped by an unexpected error: whatever it was deciding at the
        # time was rolled back.
        return [job.error or _('The job stopped with an error.')]
    return []


def busy_pks(pks):
    """Of these change request pks, the ones a background job is deciding
    right now."""
    from core.models import Job

    pairs = list(
        ChangeRequest.objects.filter(pk__in=list(pks), decision_job_id__isnull=False)
        .values_list('pk', 'decision_job_id')
    )
    if not pairs:
        return set()
    active = set(
        Job.objects.filter(pk__in={job_id for _pk, job_id in pairs}, status__in=_active_statuses())
        .values_list('pk', flat=True)
    )
    return {pk for pk, job_id in pairs if job_id in active}


def is_busy(change_request):
    return bool(busy_pks([change_request.pk]))


# ---- Deciding ----------------------------------------------------------------

def removal_order(members):
    """Requests in the order their new objects can be removed: newest first,
    so a device created in a new rack goes before the rack."""
    return sorted(members, key=lambda cr: cr.pk or 0, reverse=True)


class Outcome:
    """What deciding a list of units did. `done` counts changes applied (or
    rejected), `recorded` approvals that still need other approvers,
    `scheduled` changes approved to apply later; `failed` holds one line per
    unit left as it was."""

    def __init__(self):
        self.done = 0
        self.recorded = 0
        self.scheduled = 0
        self.scheduled_for = None
        self.have = self.need = 0
        self.failed = []
        self.failures = []

    def fail(self, pks, text):
        pks = list(pks)
        self.failed.append(f'#{pks[0]}: {text}')
        self.failures.append({'pks': pks, 'error': text})

    def as_data(self):
        return {
            'done': self.done, 'recorded': self.recorded, 'scheduled': self.scheduled,
            'failed': self.failed, 'failures': self.failures,
        }


def _error_text(error):
    if isinstance(error, (ValidationError, FieldDoesNotExist)):
        return '; '.join(getattr(error, 'messages', [str(error)]))
    return str(error)


def decide(units, decision, user, comment='', apply_at=None, outcome=None, revisions=None):
    """
    Approve or reject each unit in `units` (lists of ChangeRequests decided
    together: one request, or a bulk batch). Each unit is all or nothing; a
    unit that fails stays pending and the others go ahead. `revisions` are the
    ones the approver saw (approvals.approve). Returns an Outcome. Used both
    in the browser and by DecisionJob.
    """
    from . import approvals

    outcome = outcome or Outcome()
    for members in units:
        if not members:
            continue
        try:
            if decision == REJECT:
                with transaction.atomic():
                    for change_request in removal_order(members):
                        change_request.reject(user, comment)
                outcome.done += len(members)
                continue
            result = approvals.approve(members, user, apply_at=apply_at, revisions=revisions)
        except (AlreadyDecided, ChangeConflict, CreatedObjectInUse, ValidationError, FieldDoesNotExist) as error:
            outcome.fail([cr.pk for cr in members], _error_text(error))
            continue
        outcome.have, outcome.need = result.have, result.need
        if result.applied:
            outcome.done += len(members)
        elif result.scheduled_for:
            outcome.scheduled += len(members)
            outcome.scheduled_for = result.scheduled_for
        else:
            outcome.recorded += len(members)
    return outcome


def start(units, decision, user, comment='', apply_at=None, revisions=None):
    """
    Hand a decision to the background worker. Marks every request in `units`
    as being decided by the new job; raises Busy (and starts nothing) if a
    job is deciding any of them already. Returns the core Job.

    The worker gets only primary keys and the revisions the approver saw: it
    reloads the requests, so anything decided or updated in the meantime is
    reported as such instead of decided.
    """
    if revisions is None:
        revisions = {cr.pk: cr.revision for members in units for cr in members}
    pks = [cr.pk for members in units for cr in members]
    count = len(pks)
    first = units[0][0]
    if len(units) == 1:
        name = _('approve #{pk} ({count} changes)') if decision == APPROVE else _('reject #{pk} ({count} changes)')
    else:
        name = _('approve {count} changes') if decision == APPROVE else _('reject {count} changes')
    name = JOB_NAME_PREFIX + name.format(pk=first.pk, count=count)

    with transaction.atomic():
        # Lock the rows so two approvers can't start a job for the same
        # requests at the same moment.
        list(ChangeRequest.objects.select_for_update().filter(pk__in=pks).order_by('pk'))
        if busy_pks(pks):
            raise Busy(_('A background job is already processing the decision for these changes.'))
        job = DecisionJob.enqueue(
            name=name[:200],
            user=user,
            decision=decision,
            units=[[cr.pk for cr in members] for members in units],
            comment=comment or '',
            apply_at=apply_at.isoformat() if apply_at else None,
            revisions=revisions,
        )
        # What the request page needs to describe the job while it waits.
        job.data = {'decision': decision, 'count': count}
        job.save(update_fields=['data'])
        # A queryset update: no changelog entry or webhook for bookkeeping.
        ChangeRequest.objects.filter(pk__in=pks).update(decision_job_id=job.pk)
    return job


def run(job, decision, units, comment='', apply_at=None, log=None, revisions=None):
    """The job's work (DecisionJob.run). Returns the Outcome. `revisions` is
    None only for jobs queued before it was added."""
    from netbox.context_managers import event_tracking

    from .scheduling import _fake_request

    log = log or logger
    user = job.user
    when = parse_datetime(apply_at) if apply_at else None
    by_pk = ChangeRequest.objects.in_bulk([pk for members in units for pk in members])
    loaded = []
    outcome = Outcome()
    for members in units:
        found = [by_pk[pk] for pk in members if pk in by_pk]
        if len(found) != len(members):
            outcome.fail(members, _('The request was deleted before the job started.'))
            continue
        loaded.append(found)

    # A stand-in web request, so NetBox logs who made each change and runs
    # event rules, as for a decision made in the browser.
    with event_tracking(_fake_request(user)):
        decide(loaded, decision, user, comment=comment, apply_at=when, outcome=outcome, revisions=revisions)

    verb = _('Applied') if decision == APPROVE else _('Rejected')
    log.info(f'{verb} changes: {outcome.done}.')
    if outcome.scheduled:
        log.info(f'Changes scheduled for {outcome.scheduled_for:%Y-%m-%d %H:%M %Z}: {outcome.scheduled}.')
    if outcome.recorded:
        log.info(f'Approval recorded for changes that need more approvals: {outcome.recorded}.')
    for line in outcome.failed:
        log.warning(f'Not changed: {line}')
    return outcome


try:
    from netbox.jobs import JobRunner
except ImportError:  # pragma: no cover  (every supported NetBox has it)
    JobRunner = None

if JobRunner is not None:
    class DecisionJob(JobRunner):
        """Approves or rejects change requests in NetBox's background worker."""

        class Meta:
            name = 'Change approval decision'

        def run(self, decision, units, comment='', apply_at=None, revisions=None, **kwargs):
            from core.exceptions import JobFailed

            outcome = run(
                self.job, decision, units, comment=comment, apply_at=apply_at, log=self.logger, revisions=revisions,
            )
            self.job.data = {**(self.job.data or {}), **outcome.as_data()}
            if outcome.failed and not (outcome.done or outcome.recorded or outcome.scheduled):
                # Nothing could be decided: show the job as failed, with the
                # reasons in its log and on the request page.
                raise JobFailed()
