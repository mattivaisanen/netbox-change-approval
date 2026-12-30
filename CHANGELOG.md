# Changelog

## 0.7.4 (2026-12-30)

**Before you upgrade:** more types of objects need approval now. Scripts and
integrations that change them get a pending request, unless their user may
skip approval or a "Skip approval" rule matches.

New:
- These objects need approval too: users, groups, permissions, owners and owner
  groups, tags, custom fields and choice sets, custom links, export templates,
  webhooks, event rules, notification groups, config contexts and templates,
  image attachments, contact assignments, circuit and tunnel terminations,
  circuit group and FHRP group assignments, and the component templates of
  device and module types.
- New users, permissions, event rules, custom links and config contexts stay
  switched off until they are approved. New groups get their members and
  permissions on approval.
- Component templates of a new device type, terminations of a new circuit or
  tunnel, and contacts, images and services of a new object belong to its
  request.

Changed:
- Signing in, changing your own password and changes from single sign-on or
  LDAP do not need approval.
- Passwords in requests are stored as a hash.

Fixed:
- Changing an IP address to another one in the same network needs approval.
- Changing which rear ports a front port uses needs approval.
- A form with errors no longer submits a request.
- Changing services and VLAN groups no longer ends in a server error for people
  who need approval, and they can request to delete a virtual chassis.

## 0.7.3 (2026-12-30)

Changed:
- The Pending Approvals widget has the same margins, icon size and row height
  as NetBox's own list widgets, and the time is next to the buttons.
- Comments in the widget are easier to read: they come before the name, in
  the normal text color and size. Pending requests show their reason.

Fixed:
- In a narrow widget or on a phone, titles and comments are no longer hidden.

## 0.7.2 (2026-12-30)

Changed:
- Pointing at an icon in the Pending Approvals widget explains the status or
  the batch, not only its name.

## 0.7.1 (2026-12-30)

Changed:
- Every row in the Pending Approvals widget starts with a small icon for its
  status: Pending, Sent back, Rejected or Expired. Batches have a second icon.
  These replace the text labels after the title. Point at an icon to see its
  name.

## 0.7.0 (2026-12-22)

New:
- `manage.py` commands warn about wrong values in `configuration.py`.
- The cleanup before uninstalling is now called
  `prepare_change_approval_uninstall`. `prepare_uninstall` still works.

Changed:
- Changes made without a logged-in user (`manage.py` commands, `nbshell`) go
  through without approval, as the documentation says. Edits and deletes from
  them were held back before.
- A new object can't be rejected, withdrawn or expired while it holds other
  objects that aren't part of its request, such as an approved location in a
  new site. The message names them.
- Requests about an object that no longer exists are shown only to people who
  may view every object of its type, besides the submitter and approvers.
- Passwords and shared keys show as `********` on pages and in the REST API,
  webhooks and change log. Approving still applies the real value.
- The default webhook message escapes names and comments for HTML. Your own
  template is not changed; add `|e` to its values if it is shown as HTML.
- Buttons and headings are capitalized like NetBox's own, and buttons that do
  the same thing look the same on every page. Discard is red.
- The dates on the Away page use NetBox's date picker.
- All colors come from NetBox's theme, also in rack elevations and on the
  printed work sheet.
- The approval inbox tells superusers when no approver group is set, with a
  link to set it.
- Without an approver group, people who submit a change read that an
  administrator decides it, instead of the name of a group that is not set.
- All texts are reviewed and use clear, standard English. *Retract* is now
  *Withdraw*, *Stand-in* is *Delegate* and *Away / Stand-in* is *Out of
  Office*. Stored values, settings and API fields keep their names; column
  headings in exports and label texts in the API follow the new texts.

Fixed:
- "Decided together with" on a request page lists only requests you may see.
- Changing the interfaces or other parts of a new device that is scheduled
  cancels the schedule at once, and the submitter and approver are told when a
  schedule is dropped.
- The Comment button on a request page is no longer cut off in a narrow
  window.
- A wrong number in the work sheet's address no longer gives a server error.
- Updating a pending new object shows a confirmation again.
- Problems with marking pending objects in lists and racks are written to
  NetBox's log.
- The list of all change requests no longer shows Add, Import, Edit Selected
  and other buttons that led nowhere. The same for Import and Edit Selected
  on the approval rules list.


## 0.6.0 (2026-12-22)

Changed:
- A "Needs approval" rule now also covers edits that change only an
  object's status. **Status changes without approval** still lets them
  through where only the Default rule applies. If you have "Needs approval"
  rules, expect more requests after upgrading.
- Updating a pending new object matches the approval rules again, so the
  request can move to another approver group, number of approvals or expiry,
  and a rule can ask for a reason.
- An approval counts for the version of the request that was shown. If the
  request was updated in the meantime, nothing is approved and you are asked
  to look at it again. Approval pages left open during the upgrade have to
  be reloaded.

Fixed:
- Edits to a single object through the REST API are queued again on NetBox
  4.7.4 and later. The API answered that a request had been submitted, but
  the request was not saved.

## 0.5.9 (2026-12-07)

### New features
- Approving or rejecting many changes at once (20 or more by default) now
  runs as a NetBox background job instead of in the browser, so a big bulk
  batch can't time out or slow NetBox down. The request page shows the
  job's progress, hides the decision buttons while it runs and reloads
  when it is done. Each request or bulk batch is still all or nothing, and
  if one can't be applied the page says why. The job and its log are under
  Operations → Jobs, and NetBox notifies the approver when it finishes.
- New setting **Background jobs** (`background_threshold`) on Change
  Approval → Settings: how many changes make a decision run in the
  background. Empty turns it off.

### Improvements
- `manage.py prepare_uninstall` also cancels queued background approvals
  and rejections.

## 0.5.8 (2026-12-07)

### Bug fixes
- The Pending Approvals widget no longer shows a stray line of template
  text ("Fixed widths: opening a quick view ...") above its rows.

## 0.5.7 (2026-12-01)

### Improvements
- The Pending Approvals widget gives the comment column much more room,
  so an approver's comment (or the submitter's name) is no longer cut
  off after a few words.
- Opening a widget row now shows the full comment, or the reason typed
  with a pending change, above the field changes.

## 0.5.6 (2026-12-01)

### New features
- Edits that change only an object's status (for example planned to
  active, or active to decommissioning) now apply at once without
  approval. NetBox's change log still records them. Edits that change
  other fields as well still need approval, and so does a status change
  on an object that already has a pending request. Turn off **Status
  changes without approval** on Change Approval → Settings (or set
  `status_changes` to `False`) to have status changes approved as before.

## 0.5.5 (2026-11-21)

### New features
- A stable Python interface for other plugins and scripts,
  `netbox_change_approval.public`: group changes into one approval
  (`batch()`), check whether a model goes through approval (`is_gated()`),
  find an object's pending create request (`pending_create_for()`), list the
  change requests a user may see (`visible_change_requests()`), and status
  and action constants. See docs/integrating.md.

### Bug fixes
- REST API: a token allowed to view change requests could read requests,
  and the field values in their changes, about objects its user may not
  view. The API now follows the web UI: the user must be allowed to view
  the object, or be the request's submitter or one of its approvers. This
  also applies to approvals.
- Deleting an object that needs no approval (auto-approval rule or bypass
  permission) could fail when another plugin deleted related rows while it
  ran, because each of those deletes was checked on its own. They now
  follow the delete that started them.
- Custom validators defined in a Configuration Revision (Admin →
  Configuration History) were ignored, and the field could not be edited
  there, while the plugin was installed. They now work alongside the
  plugin, as do validators in `configuration.py`.

### Improvements
- docs/configuration.md explains how custom validators work with the
  plugin.

## 0.5.4 (2026-11-05)

### Improvements
- REST API: change requests now give the requester and the decider as
  plain fields, `submitted_by_id`, `submitted_by_username`,
  `decided_by_id` and `decided_by_username`, instead of the nested
  `submitted_by` and `decided_by` objects. Dashboards such as Grafana can
  use them as columns without unpacking. The id is null once the user is
  deleted; the username is kept. Filters are unchanged.

## 0.5.3 (2026-11-04)

### New features
- Read-only REST API at `/api/plugins/change-approval/` for dashboards
  (Grafana, Power BI), reports and scripts: `change-requests/`,
  `approvals/` and `rules/`. Change requests can be filtered by status,
  action, requester (`submitted_by_name`), decider, approver group, object
  type and dates (`submitted_at__gte=...`, `decided_at__lte=...`, ...).
  Uses NetBox's own tokens and view permissions; approvals follow the view
  permission on change requests. See docs/api.md, which includes a Grafana
  example.

### Bug fixes
- NetBox's change log API (`/api/core/object-changes/`) failed with
  "unexpected keyword argument 'nested'" when the list included a change
  to a change request or approval rule. Those entries now show the request
  or rule in brief.

## 0.5.2 (2026-11-01)

### New features
- Optional features can now be turned on and off on Change Approval →
  Settings, without a restart: Scheduled approvals, Send back, Comments,
  Stand-ins, Notifications (the bell) and Widget drawings. All are on by
  default. A feature turned off disappears from the pages and its actions
  are refused; what it made earlier stays (requests already scheduled still
  apply at their time, earlier comments stay visible, requests already sent
  back can still be revised). Turning Notifications off keeps Event Rules
  and webhooks running. Each also has a `configuration.py` key; see
  docs/configuration.md.
- The Pending Approvals widget has 40 new drawings for when nothing is
  waiting, for 60 in total, and 40 new messages. Among them: a snowman who
  loses his nose, an owl turning its head all the way round, a UFO
  borrowing a server, a carrier pigeon delivering mail, a squirrel nibbling
  a cable, a shark biting the undersea cable, routers playing ping-pong, a
  loading spinner taking a nap and a rubber stamp that only hits the table.
  Like the others, they are drawn in the theme's colors and stand still for
  users who prefer reduced motion.

### Bug fixes
- A scheduled request now applies only the version that was approved.
  Updating an approved, scheduled request drops its schedule so it is
  reviewed again, and a second approver can no longer approve a scheduled
  request and apply it at once, skipping the schedule.

### Improvements
- The widget's idle drawing and line no longer repeat when the page
  refreshes. Each user goes through all of them in a shuffled order before
  any comes back.
- The 0.5.1 changelog now lists the theme color change for pending markers,
  which was filed under 0.5.0 by mistake.

## 0.5.1 (2026-10-27)

Upgrade: run `manage.py migrate` (adds where a change request remembers
its changelog entries).

### New features
- A request resubmitted after being sent back, or updated by its submitter
  while it waits, now shows what changed since the previous revision right
  in its table of changes: the earlier value struck through, followed by
  the new one (e.g. Position (U): ~~22~~ → 24), with "Edited in revision N"
  below the table. A field new in this revision shows its value in the
  accent color; a field dropped shows its earlier value struck through.
  Shown on the request page and in the quick view of the dashboard widget
  and the Approval Inbox.

### Bug fixes
- A change request's Changelog tab was nearly always empty, because the
  request records its activity on the changed object's own changelog
  entries. The tab now lists those entries (submitted, resubmitted, sent
  back, approved, rejected, ...) together with the request's own, newest
  first. For requests from earlier versions, entries whose message names
  the request are shown.

### Improvements
- Pending change markers (row edge, action icon, banner edge, and device
  outlines in rack elevations) follow the theme's change action colors
  when a theme sets them.

## 0.5.0 (2026-10-27)

Upgrade: run `manage.py migrate` (adds where the previous revision of a
request is kept).

### New features
- Adding a comment to a change request now also runs Event Rules on
  NetBox's "Object updated", so a webhook on that event hears about
  comments. Its data names the submitter and the approver group (except the
  comment's author) in `recipients` and `recipient_emails`, and has the
  comment in the new `last_comment` field (author with e-mail, text, time).
- New event type "Change request retracted": tells the approver group's
  webhooks when the submitter takes back a request that was waiting for
  them, including "retract and edit".
- Webhook data has a new `message` field: a short ready-to-send notice
  saying who did what, which request (e.g. "Update device sw1"), the
  comment if any and an "Open in NetBox" link (as HTML). Works with the plugin's event types and with
  "Object updated". Superusers can change its text on the Settings page
  ("Webhook message", a Jinja2 template). By default lines are separated
  by a blank line, as Teams needs.
- A request resubmitted after being sent back, or edited by its submitter
  while it waits, now lists what changed since the previous revision in a
  new `revision_changes` webhook field.

### Bug fixes
- Webhooks for retracted requests, and for requests the submitter took
  back to edit (shown as "sent back"), listed nobody in `recipients` and
  had an empty `recipient_emails`. They now list the approver group with
  their e-mail addresses.

### Improvements
- The README now has a short "Uninstalling" section with the steps in
  order: decide pending requests, run `prepare_uninstall` (try
  `--dry-run` first), optionally drop the history, then remove the plugin.
- The README asks readers to read it in full before installing.

## 0.4.1 (2026-10-26)

Upgrade: run `manage.py migrate`. It keeps the names of deleted users and
approver groups on change requests, fills in names for existing requests,
and lets NetBox delete users, groups and other objects the plugin refers to.

### New features
- Deleted users still show by name on change requests: who submitted,
  decided, sent back, scheduled, approved or commented, who did field work,
  who made a change set and who last saved a setting. Pages show them as
  "alice (deleted)", so a new account with the same name isn't mistaken for
  them; the REST API and webhooks give the username with an empty id. A
  deleted approver group shows the same way. Upgrading fills in the names on existing requests
  for users who still exist. Names of users deleted before the upgrade are
  already gone.

### Bug fixes
- Approver groups can be deleted again once no rule uses them and no open
  request waits on them. Before, every old request a group had ever handled
  kept it from being deleted for good. Old requests keep showing the
  deleted group's name.
- After the plugin is removed with its history kept, NetBox can still delete
  users, groups, sites, racks and object types that old requests or rules
  mention. Before, the database refused those deletes. Installing the plugin
  again tidies up links to anything deleted in the meantime.
- `prepare_uninstall` also removes the plugin's finished background job
  records and search entries, so nothing in NetBox points at the removed
  plugin.

### Improvements
- Create / Update / Delete badges on change requests use the same color map
  as NetBox's changelog, so a theme plugin that recolors the changelog
  recolors them too. Without a theme they stay green, blue and red.
- The menu tab is now called "Change Approval", the same as the plugin's
  name in NetBox's plugin list (it was "Change Approvals").
- The waiting-for-approval banners, the menu and the notifications panel
  can now be translated, like the rest of the plugin.
- Pending colors on NetBox pages come straight from NetBox's theme, with no
  built-in fallback colors, including the Approval Inbox button's glow. The
  rack elevation drawing, which can't see the page's theme, defines its own
  named colors.
- Shorter README with a feature overview. The full guide moved to
  [docs/usage.md](docs/usage.md), and installing, upgrading and
  uninstalling to [docs/installation.md](docs/installation.md).
- README has a short Upgrading section and lists the tested NetBox
  versions (4.7.0 and 4.7.3).
- Package metadata: correct project links, an SPDX license entry, and the
  same description as in NetBox's plugin list.

## 0.4.0 (2026-10-25)

Upgrade: run `manage.py migrate`. It adds new fields (reason, schedule,
approving rule), creates the Default rule from your current default
approver group and expiry settings, and adds a database index.

### New features
- Live updates: the Pending Approvals widget and the sidebar's Approval
  Inbox count now refresh on their own every 10 seconds, without reloading
  the page. Only a tab you are looking at checks, and it checks at once
  when you come back to it. The widget is only redrawn when its requests
  changed, and waits while a dialog or a row's details are open. Every
  change is animated: new rows fade in with a blue highlight, changed rows
  flash amber, rows that left (or that you marked as read) slide out, and
  a changed count pops once. No motion if your system asks for reduced
  motion.
- Pending Approvals widget: your rejected and expired requests now show on
  the dashboard widget, with who decided and their comment. Click the eye
  ("Mark as read") to take one off the widget and out of the inbox count;
  opening the request does the same. The Approval Inbox's "Rejected or
  expired" rows have the same button.
- Change Requests tab: every gated object's page has a "Change Requests"
  tab (before Changelog) listing that object's requests, pending and
  decided, with a count. It shows only when there are any.
- `manage.py prune_change_requests --older-than DAYS` deletes finished
  requests (applied, rejected, retracted, expired) older than that, with
  their approvals, comments and field work. Pending and sent-back requests,
  and ones with field work still open, are kept. `--dry-run` only counts.
- Notifications say who did it: each one in the bell's drop-down has a
  "By: <user>" line, and the Notifications page has a "By" column. This
  covers NetBox's own notifications too, such as an Event Rule's "Object
  created" on a change request.
- Default rule: Approval Rules now ends with a "Default rule" row that
  decides every change no other rule matches. Edit it like any rule to set
  the approver group, approvals needed, reason required and expiry for
  those changes. It always needs approval and can't be deleted or disabled.
  "Needs approval" rules that leave the approver group or expiry blank use
  the Default rule's values.
- Approve now, apply later: the Approve dialog has an optional "Apply at"
  time (a maintenance window, say). The last approval then schedules the
  change instead of applying it: it stays pending and locked, shows its time
  on the request and in the inbox, and NetBox's background worker applies it
  when due (every five minutes). Approvers can apply it now or cancel the
  schedule; if it can't be applied when due, the schedule is dropped and the
  submitter and scheduler are notified.
- Every request carries a reason: NetBox's "Changelog message" box (and
  `changelog_message` in the API) is saved as the request's reason and shown
  on the request page, in the inbox, in the approvers' notification and in
  webhook data (`reason`). An approval rule can require one ("Reason
  required"), e.g. for a ticket number; the change is refused until it's
  filled in.
- A small button next to the Approval Inbox starts a change set (or opens
  the one you're working in). Hidden for superusers and users who skip
  approval. While a change set is active the button glows softly (none
  with reduced motion turned on).
- Approve, Reject, Send back, Retract and Discard open as a pop-up dialog
  over the page you're on, like NetBox's own delete dialog, instead of a
  separate page. So do Approve Selected and Reject Selected. The separate
  pages still work for direct links and browsers without JavaScript.
- Discarding a change set and marking field work done ask in the same
  pop-up style instead of the browser's plain OK/Cancel box.
- `manage.py prepare_uninstall`: run it before removing the plugin. It
  deletes notifications, bookmarks and subscriptions about change requests
  and removes the Pending Approvals widget from dashboards, which would
  otherwise give server errors on the Notifications, Bookmarks and
  Subscriptions pages (and a reset dashboard) after removal. It also
  deletes changelog and journal entries and tag assignments of the plugin's
  own objects (which break the Changelog and Journal Entries pages and their
  API), and takes the plugin's object types off custom fields, custom links,
  export templates, saved filters, tags, event rules and permissions,
  deleting the ones that were only about change approval. It warns about
  requests still pending. See "Uninstalling" in the README.

### Improvements
- Animations follow the theme: the widget's idle drawings are drawn in the
  theme's text color (black or white), with their highlights (blinking
  lights, check marks, sun, moon, beak, bobber) in NetBox's main and
  secondary colors. Live-refresh highlights use the same pair: new rows
  fade in from the main color, changed rows flash the secondary color.
- Colors follow NetBox and its theme: request and change set status badges
  now use NetBox's own status color handling, so a theme plugin that
  recolors statuses (for example "Pending" or "Applied") recolors them in
  the widget, inbox, lists and request pages too. Informational badges
  ("batch", "auto-approved", "active", change set links) use NetBox's main
  color instead of a fixed blue, and rule outcome and "scheduled" badges
  use NetBox's success/warning colors instead of fixed green/yellow.
- Pending Approvals widget: a bulk edit, import or change set is now one
  row for approvers and in your sent-back list too, as in the Approval
  Inbox, instead of one row per object. The row reads like "Edit 3
  objects" with a batch badge; Approve, Send back and Reject decide the
  whole batch, and the arrow lists every object with its changes (with a
  Revise button for each one in a sent-back batch). Rejected batches use
  the same title.
- Color themes: the plugin's buttons and badges stay readable under any
  NetBox color theme, light or dark. When a theme makes an icon or label
  too close to its button's color (say, a white button with a white
  icon), it switches to the theme's text or background color, whichever
  stands out more. When a button is nearly the same color as what is
  behind it, it gets a thin outline; otherwise buttons look exactly as the
  theme draws them. Follows light/dark switches and live updates.
- Confirmation dialogs (approve, reject, send back, retract, discard and the
  bulk approve/reject dialogs) are spaced like NetBox's own dialogs: even
  gaps between their parts, no extra empty space above the buttons, and the
  "Reason" label sits above its box without a colon. The reason box now
  also shows its help text.
- Times in the Pending Approvals widget and the Approval Inbox read "4 hours
  ago" instead of a bare "4 hours". The full date and time shows on hover.
- Approval Inbox and Pending Approvals widget: row buttons and text no
  longer sit flush against the card edge; they line up with the card header.
- Pending Approvals widget: when nothing waits on you, it shows one of twenty
  small animated drawings (a server rack on a coffee break, a cat asleep on
  a switch, a tumbleweed and more) with a light-hearted line, both picked at
  random on each visit, instead of a plain sentence on an empty card.
  Some have a twist: the clock's minute hand falls off, the rocket never
  quite makes it, the paper plane loops the loop, the hammock tips its
  server out, the fishing router reels in an old boot, birds on a cable
  hop over a passing data packet and the tumbleweed knocks the sign.
  Approvers and requesters get different lines.
  It follows the light and dark theme and stays still for users who turn
  off animations.
- Sidebar: the change set button now sits left of the Approval Inbox, and
  the count has its own box on the right, the same size as the change set
  button, in the same outlined style. When approvals need you it has an
  outline, a faint fill and a slow glow inside it, in NetBox's main color;
  with field work only it is gray. No box shows when nothing is waiting.
- Saving an approval rule checks its constraint: a misspelled field
  (`{"stauts": "planned"}`) or a wrong kind of value (`{"site": "lab"}`) is
  refused with an explanation, instead of the rule silently never matching.
- `prepare_uninstall` also deletes custom fields whose values are change
  requests or rules (they keep NetBox from cleaning up after the plugin),
  takes the plugin's events off event rules, and cancels its queued
  background jobs.
- The change request list loads faster when it shows many auto-approved
  requests.
- Auto-approved changes show the rule that approved them as the approver:
  on the request page, in the Approval Inbox and request list, in activity
  messages, and in the API (`auto_approved_by_rule`). The name stays even if
  the rule is later renamed or deleted. Older requests keep showing "Rule".
- The Approval Inbox button counts your open field work too. The badge is
  red when approvals need your attention and gray when only field work is
  left.
- The default approver group and request expiry moved from the Settings
  page into the Default rule, so the Settings page only holds plugin-wide
  options. Upgrading copies the values in effect into the Default rule.
- Marking field work done from the Approval Inbox keeps your place on the
  page instead of jumping down to the field work section.
- The "Working in change set" bar no longer shows on the change set's own
  page, whose header already has the same buttons.

### Bug fixes
- Approving, sending back, rejecting or discarding a request from the
  Pending Approvals widget no longer leaves the dashboard or reloads it:
  after you confirm, the dialog closes, the usual message pops up and the
  row slides out of the widget. Before, it opened the Change Requests list.
  If the decision fails (for example someone else decided first), you are
  still taken to the request's page to see why.
- A scheduled change could still be applied after it was retracted or
  rejected, if that happened while the background job was applying it, and
  clicking "Apply now" while the job ran could apply it twice. It is now
  checked again right before applying.
- A notification about a canceled or failed schedule now says who
  scheduled it on its "By" line.
- `migrate netbox_change_approval zero` no longer brings back the old
  "Pending Approval" tag on objects with a pending create.
- A delete request records what it removes: every field with a value and,
  for cables, both ends ("A side: sw1 eth1"). Deleting a plain cable
  recorded nothing before, so its request said "No field-level changes
  recorded".

## 0.3.3 (2026-10-23)

### New features
- Webhook data for change requests says who should be told: `recipients`
  (username, name, e-mail) and `recipient_emails` (semicolon-separated), plus
  `link`, a full link to the request when the new `netbox_url` setting is
  set. On NetBox's own "Object created/updated" events the recipients follow
  the request's status (approver group while it waits, submitter once
  decided).
- Setup guide [docs/webhooks.md](docs/webhooks.md): Event Rule and webhook
  for any service, every data field, and Power Automate examples for an
  Outlook e-mail and a Teams message to each person from the Flow bot.

## 0.3.2 (2026-10-23)

### Bug fixes
- Field work links could point at the wrong object when a name appeared in
  more than one task (a device type named like another device, say), and a
  moved device's name wasn't linked. Each task now links only the objects it
  names, left to right.

## 0.3.1 (2026-10-23)

Upgrade: run `manage.py migrate` (adds one column for work task links).

### Bug fixes
- An Event Rule on Change Request for "Object created/updated/deleted" (for
  example a webhook) crashed with "Could not determine serializer for
  netbox_change_approval.ChangeRequest". Change requests and approval rules
  now have serializers, so such rules and their webhooks work.

### Improvements
- Field work: device, rack, interface, IP and other names in each task link
  to their NetBox pages; marking a task done asks to confirm first; the
  inbox's "Your field work" shows only the jobs from your own requests
  (approvers no longer see everyone's). The work sheet page still lists all
  jobs you may see.
- The Pending Approvals widget's title opens the Approval Inbox (the extra
  link at the bottom is gone).

## 0.3.0 (2026-10-22)

Upgrade: see README "Upgrading". Run `manage.py migrate`: this release adds
and removes database tables (the old rule tables are gone; their rules were
moved to Approval Rules in 0.2.0).

### New features
- Request page: "Policy Rules" (the rule, ✓/✗ with approvals so far, eligible
  reviewers) and "Reviews" (each reviewer's Approved / Changes requested /
  Rejected, with time and comment) panels, and an "Add a Review" menu.
- Notifications for a partly approved request ("approved by bob (1 of 2)"),
  and every notification fires a NetBox event with the request's details and
  recipients, so Event Rules can e-mail or post it through a webhook.
- The Pending Approvals widget links to the Approval Inbox.
- Change sets (Change Approvals → Change Sets): start one ("Install sw1 in
  rack A3", optional ticket), make your changes as usual, then submit them
  as one item that approvers decide together. Drafts stay hidden from
  approvers until submitted. `change_sets: False` turns it off.
- Settings page (Change Approvals → Settings, superusers only): change the
  plugin's settings in NetBox instead of `configuration.py`. Each setting
  shows whether its value comes from `configuration.py`, the default or the
  page, and a saved value can be switched back to `configuration.py`.
  Changes apply at once, without a restart. `exempt_models`, the emergency
  off switch, stays `configuration.py`-only and is shown read-only.
- Field work sheet (a "Field work" section in the Approval Inbox): approved changes that
  need hands on site become plain tasks ("Mount sw1 in rack A3, U20–21",
  "Patch sw1 eth1 → pp1 port 3", "Configure 192.0.2.1/24 on sw1 eth0", moves,
  removals, modules, VMs), grouped by site
  and rack, to tick off; "Work sheet by rack" opens a printable page. Rack
  and site pages show open tasks.
  `work_sheets: False` turns it off.
- Backup approvers: on the new "Away / Stand-in" page an approver names a
  stand-in and the days they're away. Meanwhile the stand-in can decide
  requests routed to the away approver's groups, sees them in their
  Approvals list, inbox and dashboard widget, and gets the notifications
  instead.
- A device request that puts a device in a rack, takes it out or moves it
  shows the rack on the request page. For a move, the rack elevation marks
  the requested spot with a dashed outline, so the approver sees the fit and
  the neighbours.
- A new cable with an end on a new device that is still waiting for approval
  joins that device's request: its submitter can patch it freely, everyone
  else waits, and approving the device approves the cables. Its request page
  counts them.
- The Approval Inbox has an "All change requests" button.
- The Pending Approvals dashboard widget has a quick view of each request's
  changes, like the Approval Inbox.
- The Approval Inbox has pages: 50 items per section, with Previous/Next
  links. A bulk action stays one item on one page.

### Bug fixes
- The field work sheet only shows, and lets you tick off, jobs from
  requests you're allowed to see; before, any logged-in user saw and could
  tick every job.
- Starting a change set only returns to pages on this site (a crafted link
  could send you elsewhere).
- Rejecting several requests at once (a batch, or Reject Selected) no
  longer crashes when one new object depends on another (a new device in a
  new rack): newer objects are removed first. If an object can't be removed
  because something else uses it, nothing changes and the message says what
  is in the way.
- NetBox's change log named the approver as the user of an approved,
  rejected, sent-back or expired change. It now names the person who asked
  for the change; the message already says who decided ("Approved by ...").
- A new device's work sheet only listed mounting it: cables patched to it
  while it waited for approval got no task. Approving it now lists them too.
- "All Change Requests" in the Change Approvals menu was highlighted on every
  page under it (Approval Inbox, Approvals), whatever page was open.
- Two decisions on the same request at the same moment can no longer
  overwrite each other. Before, a rejection landing just after an approval
  could mark the applied change as rejected, and for a new object delete it.
  The second decision now changes nothing and says the request is already
  decided. Deciding a batch is all or nothing.
- The Changelog and Journal tabs of a change request showed what it asks for
  to users who can't open the request itself. They now follow the same rule
  as the request page.
- Files and images uploaded in an edit that waits for approval (a device
  type's images, a plugin's documents) were never stored, so approving the
  edit linked the object to a missing file. They are stored now, and deleted
  again if the request is rejected, withdrawn or expires, or the upload is
  replaced.
- The Approvals menu didn't show for members of a default approver group
  created (or renamed) after NetBox started, until a restart.
- The notification bell showed a red dot but an empty drop-down for anyone
  with a change request notification: the drop-down failed to load. It now
  lists them.

### Improvements
- Notifications say who did what ("rejected by bob: wrong rack", "bob: why
  this VLAN?"). Comment notifications go only to the submitter and the
  approver group, no longer to everyone who commented before.
- Approval Inbox and dashboard widget titles say what is requested and on
  what: "Create Rack R1", "Edit Device Access switch sw1" (devices and VMs
  include their role). Site, rack and the field changes are in the quick
  view.
- The README, configuration reference and developer guide cover change
  sets, the Field work section of the inbox, backup approvers, the rack
  preview, cables that follow a new device, change log labels for parts of
  a pending device, the compact inbox and widget, the change request page
  and the Settings page.
- Changes to the interfaces, cables and other parts of a new device that is
  still waiting for approval are labeled in the change log ("Part of
  change request #N, waiting for approval"), and no longer add a
  "Resubmitted for approval" row each time.
- Approval Inbox and dashboard widget are more compact: one line per
  request, with columns for the request, its object type, who it's from (or
  waiting on, or who decided), and how long ago, instead of two tall lines
  with an empty middle. Columns keep their place when a quick view opens,
  and ages show one unit ("10 hours"; hover for the exact time).
- Approval Inbox and dashboard widget: clicking anywhere on a request's
  row (except its links and buttons) opens its quick view, and the arrow
  points up while it's open (it never turned before). Closing a quick view
  no longer lags.
- The small change tables (batch pages, Approval Inbox quick view,
  dashboard widget) line up: same column widths in every table, every
  empty value shown as the same gray dash, and new objects show just their
  values without an empty Old column.
- The change request page is easier to decide from: one "Changes"
  table (now → requested, with "(empty)" instead of a blank), a line with
  the object's site and rack, details and comments on the side, and only
  the buttons that act on the request (no Edit, Delete, Bookmark or
  Subscribe). The title names the request and object; whole numbers no
  longer show as 10.0.
- Removed the old Approval Routing Rules, Auto-Approval Rules and Exempt
  Models pages, which Approval Rules replaced earlier. Upgrading deletes
  their old database tables and change log entries; their rules were
  already copied into Approval Rules.
- The Approvals list, Approval Inbox and Pending Approvals widget no longer
  run extra database queries for every request shown, so they stay fast
  with many pending requests.
- Opening the approve or reject page of a request that was already decided
  explains that instead of showing "not found".
- The configuration reference lists every setting; README covers inbox
  pages and file uploads in held edits.
- Tested on NetBox 4.7.0 as well as 4.7.3.

## 0.2.2 (2026-10-22)

### Bug fixes
- Opening the Approval Inbox (and other request pages) failed with
  "from_db() got an unexpected keyword argument 'fetch_mode'" on newer
  Django releases.

## 0.2.1 (2026-10-22)

### Bug fixes
- NetBox failed to start when the netbox-branching package was installed
  but not enabled as a plugin.

## 0.2.0 (2026-10-22)

Upgrade: see README "Upgrading". Run `manage.py migrate`: this release adds
database changes.

### New features
- Rules can require more than one approver, and pending requests can expire
  (per rule, or the `expire_pending_after_days` setting).
- Comments on change requests, and NetBox notifications for new, decided,
  sent-back and expired requests.
- Submitters can update their own pending request from its edit page.
- Pending objects show whether they are new, edited or deleted; components
  of a pending new device belong to the device's request.
- The REST API is gated: JSON responses (202 submitted, 409 already
  pending) instead of redirects; see README.
- Works alongside netbox-branching (approval covers main only).

### Bug fixes
- Nobody can approve, reject or send back their own request.
- Only superusers can change approval rules.
- Deleting an object queues that object, not one of its dependents.
- Tag changes, bulk "Add/Remove ..." fields and links edited from the
  other side (the ASN form's "Sites") need approval; approving tag changes
  no longer fails.
- API creates, objects created by scripts or as a side effect of a form,
  and import rows that only move an IP/MAC to another interface need
  approval.
- Bulk actions run as background jobs are handled per object.
- Deciding a bulk batch only decides the requests routed to you; every
  approver group in a batch is notified.
- Removing the tag a "skip approval" rule looks for needs approval.
- Approval pages only accept return links on this site.
- The request list follows view permission constraints.
- No database queries while NetBox starts.
- Requires NetBox 4.7 (it never worked on 4.2 as claimed).

## 0.1.0 (2026-10-21)

First version.
