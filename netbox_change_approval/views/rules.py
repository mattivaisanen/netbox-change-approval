"""Approval rules."""

from netbox.object_actions import AddObject, BulkDelete, BulkExport
from netbox.views import generic
from utilities.views import register_model_view

from .. import filtersets, forms, tables
from ..models import ApprovalRule
from ..rule_access import RuleReadMixin, RuleWriteMixin


@register_model_view(ApprovalRule, 'list', path='', detail=False)
class ApprovalRuleListView(RuleReadMixin, generic.ObjectListView):
    queryset = ApprovalRule.objects.all()
    filterset = filtersets.ApprovalRuleFilterSet
    filterset_form = forms.ApprovalRuleFilterForm
    table = tables.ApprovalRuleTable
    # Only the actions that have a page here.
    actions = (AddObject, BulkExport, BulkDelete)

    def get(self, request, *args, **kwargs):
        ApprovalRule.get_default()  # always listed, even after a database flush
        return super().get(request, *args, **kwargs)


@register_model_view(ApprovalRule)
class ApprovalRuleView(RuleReadMixin, generic.ObjectView):
    queryset = ApprovalRule.objects.all()
    template_name = 'netbox_change_approval/approvalrule.html'

    def get_permitted_actions(self, user, model=None):
        actions = super().get_permitted_actions(user, model=model)
        if getattr(model, 'is_default', False):  # editable, never deleted
            actions = [action for action in actions if action.name != 'delete']
        return actions

    def get_extra_context(self, request, instance):
        from ..gating import _default_approver_group

        default_rule = ApprovalRule.get_default()
        return {
            'default_rule': default_rule,
            'default_group': _default_approver_group(),
        }


@register_model_view(ApprovalRule, 'add', detail=False)
@register_model_view(ApprovalRule, 'edit')
class ApprovalRuleEditView(RuleWriteMixin, generic.ObjectEditView):
    queryset = ApprovalRule.objects.all()
    form = forms.ApprovalRuleForm


# The Default rule can't be deleted: it isn't in these querysets.
@register_model_view(ApprovalRule, 'delete')
class ApprovalRuleDeleteView(RuleWriteMixin, generic.ObjectDeleteView):
    queryset = ApprovalRule.objects.filter(is_default=False)


@register_model_view(ApprovalRule, 'bulk_delete', path='delete', detail=False)
class ApprovalRuleBulkDeleteView(RuleWriteMixin, generic.BulkDeleteView):
    queryset = ApprovalRule.objects.filter(is_default=False)
    filterset = filtersets.ApprovalRuleFilterSet
    table = tables.ApprovalRuleTable
