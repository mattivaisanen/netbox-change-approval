"""
Remember which background job decides a change request, so its page can show
the job's progress (background.py).
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('netbox_change_approval', '0023_changelog_links'),
    ]

    operations = [
        migrations.AddField(
            model_name='changerequest',
            name='decision_job_id',
            field=models.PositiveBigIntegerField(blank=True, editable=False, null=True),
        ),
    ]
