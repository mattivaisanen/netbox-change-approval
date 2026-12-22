"""The earlier name of prepare_change_approval_uninstall. Still works."""
from .prepare_change_approval_uninstall import Command as PrepareUninstall


class Command(PrepareUninstall):
    help = 'Same as prepare_change_approval_uninstall.'
