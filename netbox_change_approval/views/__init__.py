"""
The plugin's pages. Importing this package registers every view with NetBox
(@register_model_view), so each module is imported here.
"""
from .away import AwayView
from .changesets import ChangeSetListView, ChangeSetView
from .decisions import (
    ChangeRequestApproveView,
    ChangeRequestBulkApproveView,
    ChangeRequestBulkRejectView,
    ChangeRequestDiscardView,
    ChangeRequestRejectView,
    ChangeRequestRetractView,
    ChangeRequestReviseView,
    ChangeRequestScheduleView,
    ChangeRequestSendBackView,
)
from .inbox import InboxView, LiveRefreshView
from .requests import (
    AllChangeRequestsView,
    ApprovalsQueueView,
    ChangeRequestChangeLogView,
    ChangeRequestCommentView,
    ChangeRequestJournalView,
    ChangeRequestListView,
    ChangeRequestMarkReadView,
    ChangeRequestView,
    MyChangeRequestsView,
)
from .rules import (
    ApprovalRuleBulkDeleteView,
    ApprovalRuleDeleteView,
    ApprovalRuleEditView,
    ApprovalRuleListView,
    ApprovalRuleView,
)
from .worksheet import WorkSheetView

__all__ = (
    'AllChangeRequestsView', 'ApprovalRuleBulkDeleteView', 'ApprovalRuleDeleteView', 'ApprovalRuleEditView',
    'ApprovalRuleListView', 'ApprovalRuleView', 'ApprovalsQueueView', 'AwayView', 'ChangeRequestApproveView',
    'ChangeRequestBulkApproveView', 'ChangeRequestBulkRejectView', 'ChangeRequestChangeLogView',
    'ChangeRequestCommentView', 'ChangeRequestDiscardView', 'ChangeRequestJournalView', 'ChangeRequestListView',
    'ChangeRequestMarkReadView', 'ChangeRequestRejectView', 'ChangeRequestRetractView', 'ChangeRequestReviseView',
    'ChangeRequestScheduleView', 'ChangeRequestSendBackView', 'ChangeRequestView', 'ChangeSetListView',
    'ChangeSetView', 'InboxView', 'LiveRefreshView', 'MyChangeRequestsView', 'WorkSheetView',
)
