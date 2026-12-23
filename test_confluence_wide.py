"""Confluence wide stop (CONFLUENCE_WIDE): the 24 Dec 2026 4-year winner as a frozen XAUUSD paper agent."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import live_test_confluence as lc
from live_test import LiveTestEngine, build_agent, ensure_default_agents

DAY = 86400 * 20000


def analyse(agent, now, atr=4.0, price=2000.0):
    """The agent's real evaluate and scoring call, with only the frames and the five factors faked."""
    seen = {}

    def score(m15, h1, h4, bid, ask, point, digits, cfg, at):
        c = seen['conf'] = cfg['confluence']
        return dict(analysis_id='1', score=3, factors=[], condition={'side': 'BUY'}, entry_plan=dict(
            id='1:BUY', side='BUY', entry=ask, stop_loss=ask - c['sl_atr'] * atr,
            tp1=ask + c['tp1_atr'] * atr, tp2=ask + c['tp2_atr'] * atr))
    state = {}
    quote = SimpleNamespace(symbol='XAUUSD', bid=price - .1, ask=price, digits=2)
    with mock.patch.object(lc, 'live_frames', return_value=(None, None, None)), \
            mock.patch('confluence_strategy.evaluate', side_effect=score):
        sig = agent.evaluate(now, quote, [SimpleNamespace(time=now - 900)], .01, state, market=object(), symbol='XAUUSD')
    return sig, state.get('_emit', []), seen['conf']


class Wide(unittest.TestCase):
    def setUp(self):
        self.agent = build_agent('CONFLUENCE_WIDE', {})

    def test_stop_three_atr_target_three_r_nothing_else(self):
        sig, _, conf = analyse(self.agent, DAY + 8 * 3600)
        self.assertEqual((sig['initial_sl'], sig['initial_tp']), (2000 - 12, 2000 + 36))
        for k in ('trail_activation_r', 'trail_distance_r', 'partial_price', 'partial_fraction', 'be_on_partial'):
            self.assertNotIn(k, sig['extra'])
        self.assertEqual((conf['min_score'], conf['skip_extended_r']), (3, .75))   # .75R of 3 ATR = live's 1.5R of 1.5 ATR

    def test_entries_only_0900_to_0300_myt(self):
        for hhmm, kept in ((59, False), (60, True), (18 * 60 + 59, True), (19 * 60, False)):   # UTC minutes
            sig, events, _ = analyse(self.agent, DAY + hhmm * 60)
            self.assertEqual(sig is not None, kept, hhmm)
            if not kept:
                self.assertEqual(events[0]['reason'], 'OUTSIDE_PAIR_HOURS')

    def test_label(self):
        self.assertEqual(self.agent.label(), 'Confluence test · wide stop 3 ATR · 3R · 09-03 MYT')

    def test_registered_once_paused_and_not_moved_by_live_settings(self):
        from dashboard_store import Store
        with tempfile.TemporaryDirectory() as d:
            eng = LiveTestEngine(Store(Path(d) / 'x.sqlite3'), None)
            for cfg in ({}, {'confluence': {'min_score': 5, 'sl_atr': 1.0}}):
                ensure_default_agents(eng, cfg)
            got = [(la.base_symbol, la.status, la.agent.config_id) for la in eng.agents.values()
                   if la.agent.strategy_id == 'CONFLUENCE_WIDE']
            self.assertEqual(got, [('XAUUSD', 'PAUSED', self.agent.config_id)])


if __name__ == '__main__':
    unittest.main()
