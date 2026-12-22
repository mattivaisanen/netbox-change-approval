from django import forms
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from core.models import ObjectType
from netbox.forms import NetBoxModelFilterSetForm, NetBoxModelForm
from users.models import Group, User
from utilities.forms.fields import ContentTypeChoiceField, DynamicModelChoiceField, JSONField
from utilities.forms.forms import ConfirmationForm
from utilities.forms.rendering import FieldSet
from utilities.forms.widgets import DatePicker

from .discovery import iter_gated_models
from .models import (
    ActionChoices,
    ApprovalRule,
    AutoApprovalActionChoices,
    ChangeRequest,
    RuleOutcomeChoices,
    StatusChoices,
)


def _gated_object_types():
    query = Q()
    for model in iter_gated_models():
        query |= Q(app_label=model._meta.app_label, model=model._meta.model_name)
    if not query:
        return ObjectType.objects.none()
    return ObjectType.objects.filter(query).order_by('app_label', 'model')


class BaseRuleForm(NetBoxModelForm):
    content_type = ContentTypeChoiceField(
        queryset=ObjectType.objects.none(),
        required=False,
        label=_('Object type'),
        help_text=_('Leave blank to apply the rule to all object types that require approval.'),
    )
    constraint = JSONField(
        required=False,
        label=_('Constraint'),
        help_text=_(
            'Optional. A filter in the same format as the constraints of NetBox permissions. Leave blank to '
            'match all objects.'
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['content_type'].queryset = _gated_object_types()

    def clean(self):
        super().clean()
        # A typo in the constraint would otherwise only show by the rule
        # silently never matching.
        if self.cleaned_data.get('constraint'):
            from .matching import constraint_errors

            object_type = self.cleaned_data.get('content_type')
            model = object_type.model_class() if object_type is not None else None
            models = [model] if model is not None else list(iter_gated_models())
            errors = constraint_errors(self.cleaned_data['constraint'], models)
            if errors:
                self.add_error('constraint', errors)
        return self.cleaned_data


class ApprovalRuleForm(BaseRuleForm):
    approver_group = DynamicModelChoiceField(
        queryset=Group.objects.all(),
        required=False,
        label=_('Approver group'),
        help_text=_('Used only with "Needs approval". Leave blank to use the approver group of the Default '
                    'rule.'),
    )

    fieldsets = (
        FieldSet('description', 'priority', 'enabled', name=_('Rule')),
        FieldSet('content_type', 'constraint', 'action', name=_('Applies to')),
        FieldSet(
            'outcome', 'approver_group', 'required_approvals', 'require_reason', 'expire_after_days', name=_('Outcome')
        ),
    )

    class Meta:
        model = ApprovalRule
        fields = (
            'priority', 'content_type', 'constraint', 'action', 'outcome', 'approver_group',
            'required_approvals', 'require_reason', 'expire_after_days', 'enabled', 'description', 'tags',
        )

    #: What the Default rule's edit form leaves out: it matches everything no
    #: other rule matches, always needs approval, and is always on.
    DEFAULT_RULE_FIXED = ('priority', 'enabled', 'content_type', 'constraint', 'action', 'outcome')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.is_default:
            for name in self.DEFAULT_RULE_FIXED:
                self.fields.pop(name, None)
            self.fields['approver_group'].help_text = _(
                'This group approves all changes that match no other rule. It also approves changes from '
                '"Needs approval" rules without an approver group. If no group is selected, only superusers '
                'can decide these changes.'
            )
            self.fields['expire_after_days'].help_text = _(
                'Also used by "Needs approval" rules that leave this field blank. Leave blank or enter 0 for '
                'no expiry.'
            )
            self.fieldsets = (
                FieldSet('description', name=_('Rule')),
                FieldSet(
                    'approver_group', 'required_approvals', 'require_reason', 'expire_after_days',
                    name=_('Outcome: needs approval'),
                ),
            )

    def clean(self):
        super().clean()
        group = self.cleaned_data.get('approver_group')
        needed = self.cleaned_data.get('required_approvals') or 1
        outcome = RuleOutcomeChoices.REQUIRE if self.instance.is_default else self.cleaned_data.get('outcome')
        if outcome == RuleOutcomeChoices.REQUIRE and needed > 1:
            if group is None:
                from .gating import _config_approver_group, _default_approver_group
                group = _config_approver_group() if self.instance.is_default else _default_approver_group()
            members = group.users.filter(is_active=True).count() if group is not None else 0
            # The submitter can't approve their own request, so one more member
            # than approvals needed is required for everyone to be able to submit.
            if members < needed:
                raise forms.ValidationError({
                    'required_approvals': _(
                        'The approver group does not have enough active members. Approvals needed: '
                        '%(needed)d. Active members: %(members)d.'
                    ) % {'members': members, 'needed': needed},
                })


class ApprovalRuleFilterForm(NetBoxModelFilterSetForm):
    model = ApprovalRule
    content_type = ContentTypeChoiceField(queryset=ObjectType.objects.none(), required=False)
    outcome = forms.MultipleChoiceField(choices=RuleOutcomeChoices.choices, required=False)
    action = forms.MultipleChoiceField(choices=AutoApprovalActionChoices.choices, required=False)
    enabled = forms.NullBooleanField(required=False, widget=forms.Select(choices=(
        ('', '---------'), ('true', _('Yes')), ('false', _('No')),
    )))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['content_type'].queryset = _gated_object_types()


class ChangeRequestFilterForm(NetBoxModelFilterSetForm):
    model = ChangeRequest
    status = forms.ChoiceField(required=False, choices=StatusChoices.choices)
    action = forms.ChoiceField(required=False, choices=ActionChoices.choices)
    content_type = ContentTypeChoiceField(queryset=ObjectType.objects.none(), required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['content_type'].queryset = _gated_object_types()


class ChangeRequestApproveForm(ConfirmationForm):
    """Approve now, or at a chosen time (scheduling.py)."""
    # Which revision of each request the approver is looking at (approvals.format_revisions).
    seen = forms.CharField(required=False, widget=forms.HiddenInput())
    apply_at = forms.DateTimeField(
        required=False,
        label=_('Apply at'),
        input_formats=['%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M'],
        widget=forms.DateTimeInput(attrs={'type': 'datetime-local', 'class': 'form-control'}, format='%Y-%m-%dT%H:%M'),
        help_text=_(
            'Optional. The change is applied at this time, for example during a maintenance window. Until '
            'then, the object cannot be changed.'
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .features import SCHEDULED_APPROVALS, on

        if not on(SCHEDULED_APPROVALS):
            del self.fields['apply_at']


class ChangeRequestRejectForm(ConfirmationForm):
    comment = forms.CharField(
        label=_('Reason'),
        widget=forms.Textarea(attrs={'rows': 3}),
        help_text=_('Required. The submitter sees this text. If the request is part of a batch, the reason '
                    'applies to the whole batch.'),
    )


class ChangeRequestSendBackForm(ConfirmationForm):
    comment = forms.CharField(
        label=_('Requested changes'),
        widget=forms.Textarea(attrs={'rows': 3}),
        help_text=_(
            'Required. The submitter sees this text and can then revise and resubmit the request. If the '
            'request is part of a batch, the text applies to the whole batch.'
        ),
    )


class ChangeRequestBulkRejectForm(forms.Form):
    comment = forms.CharField(
        label=_('Reason'),
        widget=forms.Textarea(attrs={'rows': 3}),
        help_text=_('Required. The submitters of all selected requests see this text.'),
    )


class ChangeRequestCommentForm(forms.Form):
    text = forms.CharField(
        label=_('Comment'),
        max_length=2000,
        widget=forms.Textarea(attrs={'rows': 2, 'class': 'form-control', 'placeholder': _('Write a question or '
                                                                                          'a comment…')}),
    )


class AwayForm(forms.Form):
    """The Away page: who decides for you while you're away (absence.py)."""
    stand_in = DynamicModelChoiceField(
        queryset=User.objects.filter(is_active=True),
        label=_('Delegate'),
        help_text=_('This person decides the requests of your approver groups while you are away.'),
    )
    starts = forms.DateField(label=_('From'), widget=DatePicker())
    ends = forms.DateField(
        label=_('Until'), required=False,
        widget=DatePicker(),
        help_text=_('The last day you are away. Leave blank if you do not know it yet.'),
    )
    note = forms.CharField(
        label=_('Note'), required=False, max_length=200, widget=forms.TextInput(attrs={'class': 'form-control'})
    )

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean(self):
        data = super().clean()
        stand_in = data.get('stand_in')
        if stand_in is not None and self.user is not None and stand_in.pk == self.user.pk:
            raise forms.ValidationError({'stand_in': _('Select another person.')})
        if data.get('starts') and data.get('ends') and data['ends'] < data['starts']:
            raise forms.ValidationError({'ends': _('The date must be the same as or after the start date.')})
        return data


class ChangeSetForm(forms.Form):
    name = forms.CharField(
        label=_('Name'), max_length=100,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': _('For example, Install sw1 in '
                                                                                'rack A3')}),
    )
    ticket = forms.CharField(
        label=_('Ticket'), max_length=100, required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': _('optional')}),
    )
