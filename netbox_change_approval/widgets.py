"""
A bespoke dashboard widget, not a reliance on NetBox's generic ObjectListWidget/
ObjectCountsWidget pointed at ChangeRequest — those work (both are fully usable
against this plugin's models; confirmed live), but show every change request
unfiltered and have no inline decide action, which is the whole reason someone
would want this on their homepage in the first place: "approve right from
there" (see README "Task 9"). This one scopes to "routed to me, still pending"
and links straight to approve/reject.
"""
import hashlib
import random

from django.middleware.csrf import get_token
from django.template.loader import render_to_string

# Not gettext_lazy: DashboardWidget.__str__ returns `self.title` (derived from
# default_title) directly, with no str() wrapper — Python's __str__ dunder
# requires an actual str back, and a lazy proxy fails that with "__str__
# returned non-string (type __proxy__)" the moment anything calls str() on a
# widget instance. NetBox's own widgets (extras/dashboard/widgets.py) import
# the non-lazy gettext for exactly this reason — matching that here, not a
# general lazy-vs-eager style choice.
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop

from extras.dashboard.utils import register_widget
from extras.dashboard.widgets import DashboardWidget

from . import features, permissions

# Shown when nothing waits on the user: a random drawing from
# templates/netbox_change_approval/inc/idle/ and a random line, IDLE_LINES
# for approvers and REQUESTER_IDLE_LINES for everyone else. Neither repeats
# on the next refresh (see pick_without_repeat).
IDLE_DRAWINGS = (
    'coffee', 'hammock', 'cat', 'duck', 'fishing',
    'night', 'plane', 'tumbleweed', 'checklist', 'beach',
    'snail', 'kite', 'balloon', 'plant', 'fishbowl',
    'rocket', 'campfire', 'clock', 'windmill', 'birds',
    'kettle', 'snowman', 'lighthouse', 'hourglass', 'yoyo',
    'vacuum', 'ufo', 'sheep', 'basketball', 'satellite',
    'paperboat', 'dominoes', 'juggler', 'bee', 'ghost',
    'bowling', 'owl', 'cradle', 'frog', 'printer',
    'dragon', 'disco', 'octopus', 'portal', 'pigeon',
    'meditate', 'cloud', 'bottle', 'blackhole', 'blocks',
    'shark', 'squirrel', 'skateboard', 'hypnosis', 'magician',
    'stamp', 'drone', 'pingpong', 'spinner', 'bubblewrap',
)
IDLE_LINES = (
    gettext_noop('Nothing awaiting approval. The racks are humming quietly.'),
    gettext_noop('Inbox zero. Even the patch cables are relaxing.'),
    gettext_noop('Not a single change request in sight.'),
    gettext_noop('The approval queue has taken the day off.'),
    gettext_noop('Quiet on the change front.'),
    gettext_noop('Every port in its happy place.'),
    gettext_noop('Nothing to sign off. The network is behaving itself.'),
    gettext_noop('All quiet. Even the LEDs are blinking slower.'),
    gettext_noop('Change window wide open, nobody climbing through.'),
    gettext_noop('The rubber stamp is gathering dust.'),
    gettext_noop('Nothing to approve. The kettle has time to boil.'),
    gettext_noop('Approval queue empty. Even the UPS is on standby.'),
    gettext_noop('No requests to review. The servers are counting sheep.'),
    gettext_noop('Nothing pending. The change board could take a long lunch.'),
    gettext_noop('Nothing to sign. The pen is on a coffee break.'),
    gettext_noop('Queue empty. Somewhere a switch is enjoying the silence.'),
    gettext_noop('No approvals needed. The fiber is glowing with pride.'),
    gettext_noop('Nothing in the queue. Not even a typo to catch.'),
    gettext_noop('All clear. The rack doors can stay shut today.'),
    gettext_noop('No change requests. The maintenance window is just a window.'),
    gettext_noop('Inbox guarded by a dragon. Nothing got past it.'),
    gettext_noop('No approvals waiting. The packets are throwing a disco.'),
    gettext_noop('A carrier pigeon checked twice. No requests today.'),
    gettext_noop('The approval queue fell into a black hole. Nobody minds.'),
    gettext_noop('Nothing to approve. The servers are meditating. Ommm.'),
    gettext_noop('The magician reached into the queue and found only a rabbit.'),
    gettext_noop('Nothing pending. A squirrel is inspecting the cables instead.'),
    gettext_noop('All quiet. Two routers are playing ping-pong to pass the time.'),
    gettext_noop('Your approval powers are not needed today. Hang up the cape.'),
    gettext_noop('No changes to review. The shark is keeping an eye on the undersea cable.'),
)
REQUESTER_IDLE_LINES = (
    gettext_noop('Nothing sent back. Clean changes all round.'),
    gettext_noop('No revisions needed. The approvers seem pleased.'),
    gettext_noop('Every request through. The network says thanks.'),
    gettext_noop('Nothing bounced back. Every cable stayed put.'),
    gettext_noop('No changes waiting on a fix.'),
    gettext_noop('All requests settled. A fine moment for coffee.'),
    gettext_noop('Nothing to revise. The servers are taking it easy too.'),
    gettext_noop('Paperwork done. Tumbleweed territory.'),
    gettext_noop('Nothing sent back. Your changes passed with flying colors.'),
    gettext_noop('No requests waiting on you. Go stretch your legs.'),
    gettext_noop('Nothing returned. The approvers had no notes.'),
    gettext_noop('All your changes are in good hands.'),
    gettext_noop('Nothing to fix. Even the cable labels are straight.'),
    gettext_noop('No revisions requested. Smooth sailing.'),
    gettext_noop('Your requests are all settled. The data center hums along.'),
    gettext_noop('Nothing to redo. Every VLAN right where it belongs.'),
    gettext_noop('No homework from the approvers today.'),
    gettext_noop('Clean slate. Not a single request needs your attention.'),
    gettext_noop('Nothing sent back. The bubble wrap is all yours.'),
    gettext_noop('No requests returned. Time for a kickflip.'),
    gettext_noop('Nothing came back. Not even a message in a bottle.'),
    gettext_noop('Everything went through. The loading spinner is taking a nap.'),
    gettext_noop('No fixes needed. The cloud is just raining ones and zeros.'),
    gettext_noop('Nothing bounced. The portal delivered every change.'),
    gettext_noop('All your requests landed. Even the delivery drone is impressed.'),
    gettext_noop('No revisions. Every block fell into place.'),
    gettext_noop('Nothing to redo. You are getting very, very relaxed.'),
    gettext_noop('Nothing returned. The octopus has all eight arms free.'),
)


def pick_without_repeat(request, key, options):
    """
    A random item of `options` that differs from the one this user saw last.

    Works like a shuffled deck kept in the user's session: every option comes
    up once before any comes back, and a new deck never starts with the item
    the previous deck ended on. Without a session (or with one option) it is
    a plain random choice.
    """
    session = getattr(request, 'session', None)
    if session is None or len(options) < 2:
        return random.choice(options)
    last = session.get(f'{key}_last')
    deck = [i for i in session.get(key, []) if isinstance(i, int) and 0 <= i < len(options) and i != last]
    if not deck:
        deck = random.sample(range(len(options)), len(options))
        if deck[-1] == last:
            # The deck is dealt from the end.
            deck[0], deck[-1] = deck[-1], deck[0]
    choice = deck.pop()
    session[key] = deck
    session[f'{key}_last'] = choice
    return options[choice]



@register_widget
class ApprovalsWidget(DashboardWidget):
    default_title = _('Pending Approvals')
    description = _(
        'Change requests routed to you for approval, and your own requests sent back to you, '
        'rejected or expired, with quick links to act on each one.'
    )
    template_name = 'netbox_change_approval/dashboard_widget.html'
    width = 12
    height = 4

    def render(self, request):
        if not request.user.is_authenticated:
            return ''
        return self._render(request, self._items(request.user))

    def live(self, request, known_sig=None):
        """
        (signature, html) for the page's background refresh (views.LiveRefreshView).
        html is None when nothing in the widget changed since `known_sig`, so
        an unchanged widget isn't redrawn (and its idle drawing doesn't swap).
        """
        items = self._items(request.user)
        sig = self.signature(*items)
        if sig == known_sig:
            return sig, None
        return sig, self._render(request, items)

    @staticmethod
    def signature(rows, sent_back, closed):
        """Short fingerprint of what the widget shows: which requests (a batch
        is one row), whether you may decide them, which revision, and how many
        are in each batch."""
        parts = (
            [('p', item['lead'].pk, item['lead'].revision, can, len(item['members'])) for item, can in rows]
            + [('s', item['lead'].pk, item['lead'].revision, str(item['lead'].decided_at), len(item['members']))
               for item in sent_back]
            + [('c', item['lead'].pk, len(item['members'])) for item in closed]
        )
        return hashlib.sha1(repr(parts).encode()).hexdigest()[:16]

    def _items(self, user):
        """(pending, sent back, rejected or expired), each a list of inbox
        items ({'lead', 'members'}): a bulk edit or change set is one row,
        as in the Approval Inbox, because deciding it decides the batch."""
        from .absence import decide_group_ids
        from .inbox import _decide, _rejected, _sent_back, group_items

        related = ('content_type', 'submitted_by', 'decided_by', 'approver_group')
        group_ids = decide_group_ids(user)
        rows = [
            (
                item,
                item['lead'].submitted_by_id != user.pk
                and (user.is_superuser or item['lead'].approver_group_id in group_ids),
            )
            for item in group_items(_decide(user).select_related(*related), limit=10)
        ]
        # Your own requests sent back to you (or retracted to edit), with Revise.
        sent_back = group_items(_sent_back(user).select_related(*related), limit=10)
        # Your rejected and expired requests not read yet, each with Mark as
        # read (opening the request marks it read too).
        closed = group_items(_rejected(user).select_related(*related), limit=10)
        return rows, sent_back, closed

    def _render(self, request, items):
        rows, sent_back, closed = items
        is_approver = request.user.has_perm(
            f'netbox_change_approval.{permissions.IS_APPROVER_ACTION}_changerequest'
        )
        idle_line = _(pick_without_repeat(
            request, 'nbca_idle_line' if is_approver else 'nbca_idle_requester_line',
            IDLE_LINES if is_approver else REQUESTER_IDLE_LINES,
        ))
        # Field changes for each row's quick view (the arrow), as in the inbox.
        from .diff_display import _diff_rows, mark_revision_changes, prefetch_display_names

        # Every member of each batch (its quick view lists them all), and each
        # lead (a separate instance when it heads a batch).
        items_shown = [item for item, _can in rows] + sent_back + closed
        shown = [item['lead'] for item in items_shown] + [cr for item in items_shown for cr in item['members']]
        names = prefetch_display_names(shown)
        from .titles import attach_titles
        attach_titles(shown)
        for cr in shown:
            cr.quick_rows = mark_revision_changes(cr, _diff_rows(cr, names=names), names)
        return render_to_string(self.template_name, {
            'change_requests': rows, 'sent_back': sent_back, 'closed': closed, 'idle_line': idle_line,
            'live_sig': self.signature(rows, sent_back, closed),
            'send_back_on': features.on(features.SEND_BACK),
            'csrf_token': get_token(request) if closed else '',
            'idle_drawing': 'netbox_change_approval/inc/idle/{}.html'.format(
                pick_without_repeat(request, 'nbca_idle_drawing', IDLE_DRAWINGS)
            ) if features.on(features.WIDGET_DRAWINGS) else None,
        })
