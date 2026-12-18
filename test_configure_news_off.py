"""configure_news_off: switches the news filter off with a backup, keeping every other setting."""
import json
import tempfile
import unittest
from pathlib import Path

import configure_news_off


class NewsOffTest(unittest.TestCase):
    def test_switches_off_and_keeps_the_rest(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg = {'symbols': ['XAUUSD'], 'terminal_path': 'C:/x/terminal64.exe',
                   'news_filter': {'enabled': True, 'provider': 'mt5', 'before_minutes': 45, 'after_minutes': 30,
                                   'symbol_currencies': {'BTCUSD': ['USD']}}}
            (root / 'config.json').write_text(json.dumps(cfg), encoding='utf-8')
            configure_news_off.main(root)
            got = json.loads((root / 'config.json').read_text(encoding='utf-8'))
            self.assertIs(got['news_filter']['enabled'], False)
            got['news_filter']['enabled'] = True
            self.assertEqual(got, cfg)
            backups = list(root.glob('config.before_news_off.*.json'))
            self.assertEqual(len(backups), 1)
            self.assertEqual(json.loads(backups[0].read_text(encoding='utf-8')), cfg)

    def test_missing_config_stops(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SystemExit):
                configure_news_off.main(Path(d))

    def test_launcher_has_the_button(self):
        src = (Path(__file__).with_name('launcher.py')).read_text(encoding='utf-8')
        self.assertIn("('Disable MT5 news','configure_news_off.py')", src)


if __name__ == '__main__':
    unittest.main()
