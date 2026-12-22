from django.core.management.base import BaseCommand

from netbox_change_approval.expiry import expire_overdue


class Command(BaseCommand):
    help = (
        'Expire change requests that were not decided before their deadline. The deadline comes from the '
        'rule setting "Expire after".'
    )

    def handle(self, *args, **options):
        count = expire_overdue()
        self.stdout.write(f'Expired change requests: {count}.')
