from unittest import mock

from django.test import SimpleTestCase

from .. import theme_colors
from ..rack_styling import SVG_COLOR_VARIABLES


class ThemeColorsTests(SimpleTestCase):
    """Rack pictures take their colors from NetBox's stylesheet."""

    def setUp(self):
        self._forget()
        self.addCleanup(self._forget)

    @staticmethod
    def _forget():
        theme_colors._stylesheet.cache_clear()
        theme_colors.value.cache_clear()

    def test_netbox_has_every_color_used(self):
        rule = theme_colors.root_rule(SVG_COLOR_VARIABLES)
        for name in ('warning', 'green', 'blue', 'red'):
            self.assertIn(f'--tblr-{name}: ', rule)
        self.assertNotIn(theme_colors.FALLBACK, rule)
        self.assertNotIn('var(', rule)

    def test_variables_inside_variables(self):
        css = ':root{--tblr-a:var(--tblr-b);--tblr-b:teal;--tblr-loop:var(--tblr-loop)}'
        with mock.patch.object(theme_colors, '_stylesheet', return_value=css):
            self.assertEqual(theme_colors.value('a'), 'teal')
            self.assertEqual(theme_colors.value('loop'), theme_colors.FALLBACK)

    def test_unreadable_stylesheet_does_not_break_the_picture(self):
        with (
            mock.patch.object(theme_colors.finders, 'find', return_value='/nonexistent/netbox.css'),
            self.assertLogs('netbox_change_approval', 'WARNING'),
        ):
            self.assertEqual(theme_colors.value('red'), theme_colors.FALLBACK)
