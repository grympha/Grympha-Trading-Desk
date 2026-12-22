"""The bot loop writes its heartbeat every cycle, even when no scanner recorded anything (all pairs off).
Bug 2 Dec 2026: with every BBMA pair off the dashboard showed the bot offline / stale between
Confluence checks (every 5 minutes) although the bot was running and trading."""
import json
import tempfile
import unittest
from pathlib import Path

from dashboard_store import Store


class Heartbeat(unittest.TestCase):
    def test_beat_writes_the_heartbeat(self):
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / 'db.sqlite3')
            store.beat(1234.5)
            with store.connect() as db:
                self.assertEqual(json.loads(db.execute("SELECT value FROM meta WHERE key='heartbeat'").fetchone()[0]), 1234.5)

    def test_bot_loop_beats_every_cycle(self):
        src = (Path(__file__).parent / 'bbma_bot.py').read_text(encoding='utf-8')
        loop_end = src.index("wake=next_wake(time.time(),cfg['poll_seconds'])")   # the wait between cycles
        self.assertIn('store.beat()', src[loop_end - 300:loop_end])


if __name__ == '__main__':
    unittest.main()
