"""Overview chart for promoted agents: the server relabels an agent trade's strategy ("LT · <label>") and
keeps the ledger id in ledger_strategy; the page must match agents on ledger_strategy (bug 1 Dec 2026:
no entry / SL / TP was drawn for promoted agents)."""
import json
import re
import unittest
from pathlib import Path

from demo_execution import public

ROOT = Path(__file__).parent


class AgentTradeOnChart(unittest.TestCase):
    def test_public_row_keeps_the_ledger_id(self):
        row = dict(payload=json.dumps({'agent_label': 'S&R Zones', 'actual_sl': 2.0}), key='k', setup_key='s',
                   strategy='AGENT:ade82f6d', symbol='BTCUSD', status='OPEN', created=1.0, updated=2.0)
        p = public(row)
        self.assertEqual(p['strategy'], 'LT · S&R Zones')
        self.assertEqual(p['ledger_strategy'], 'AGENT:ade82f6d')

    def test_overview_matches_agents_on_the_ledger_id(self):
        src = (ROOT / 'js' / 'overview.js').read_text(encoding='utf-8')
        body = re.search(r'function agentTrade\(s,agent\)\{(.*?)\n\}', src, re.S).group(1)
        self.assertIn('isAgentLedger(d,agent.ledger)', body)
        self.assertIn('(d.ledger_strategy||d.strategy)===ledger', src)
        self.assertNotIn('d.strategy===agent.ledger', src)


if __name__ == '__main__':
    unittest.main()
