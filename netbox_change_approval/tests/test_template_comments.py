"""Django's {# ... #} comments end at the line break: one spread over several
lines is not a comment at all and shows up as text on the page. Use
{% comment %} ... {% endcomment %} (or one {# #} per line) instead."""
import re
from pathlib import Path

from django.test import SimpleTestCase

TEMPLATES = Path(__file__).resolve().parent.parent / 'templates'
# A {# with no closing #} later on the same line.
UNCLOSED = re.compile(r'\{#(?!.*#\})')


class TemplateCommentTest(SimpleTestCase):

    def test_no_multiline_hash_comments(self):
        found = []
        for path in TEMPLATES.rglob('*.html'):
            for number, line in enumerate(path.read_text().splitlines(), 1):
                if UNCLOSED.search(line):
                    found.append(f'{path.relative_to(TEMPLATES)}:{number}')
        self.assertEqual(found, [], 'Multi-line {# #} comments render as text')
