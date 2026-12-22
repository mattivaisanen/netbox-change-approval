"""
NetBox's own colors for pictures that are separate files.

A page's color variables do not reach an SVG shown as a picture (in a rack
elevation), so the ones it uses are read from NetBox's stylesheet and written
into it. The plugin keeps no colors of its own.
"""
import logging
import re
from functools import cache

from django.contrib.staticfiles import finders
from django.contrib.staticfiles.storage import staticfiles_storage

logger = logging.getLogger('netbox_change_approval')

#: Used when NetBox's stylesheet has no such color: the text color around it.
FALLBACK = 'currentColor'


@cache
def _stylesheet():
    """NetBox's stylesheet, read once. Empty if it can't be read, so that a
    rack elevation is still drawn."""
    try:
        path = finders.find('netbox.css') or staticfiles_storage.path('netbox.css')
        with open(path, encoding='utf-8') as file:
            return file.read()
    except (OSError, NotImplementedError):  # missing, or static files kept on another server
        logger.warning('The stylesheet of NetBox cannot be read, so pending devices are marked without '
                       'colors in rack elevations')
        return ''


@cache
def value(name, seen=()):
    """The first value of --tblr-<name> (the light theme's), with variables
    inside it worked out. `seen` stops variables that refer to each other."""
    match = re.search(rf'--tblr-{re.escape(name)}: *([^;}}]+)', _stylesheet())
    if match is None or name in seen:
        return FALLBACK
    return re.sub(
        r'var\(--tblr-([a-z0-9-]+)\)',
        lambda inner: value(inner[1], (*seen, name)),
        match[1].strip(),
    )


def root_rule(text):
    """A :root rule with every --tblr-* variable used in `text`."""
    names = sorted(set(re.findall(r'var\(--tblr-([a-z0-9-]+)\)', text)))
    return ':root { ' + ' '.join(f'--tblr-{name}: {value(name)};' for name in names) + ' }'
