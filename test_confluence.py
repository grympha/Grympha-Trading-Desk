import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
import pandas as pd
from confluence_strategy import evaluate, Runner

CFG=dict(symbols=['XAUUSD'],poll_seconds=15,confluence={'min_score':3})


def frames():
    m15=pd.DataFrame([dict(time=900,close=100.,open=99.,high=101.,low=99.,ema9=100.,ema21=99.,ema50=98.,rsi=50.,macd=2.,macd_signal=1.,atr=2.,mid=100.,upper=104.,lower=96.)])
    h1=pd.DataFrame([dict(low=99.8,high=101.,ema9=103.,ema21=102.,ema50=101.)])
    h4=pd.DataFrame([dict(close=110.,ema50=105.,ema200=100.)])
    return m15,h1,h4


class Confluence(unittest.TestCase):
    def test_five_factors_and_original_atr_targets(self):
        r=evaluate(*frames(),100.,100.2,.01,2,CFG,1850)
        self.assertEqual(r['score'],5)
        self.assertTrue(r['qualified'])
        p=r['entry_plan'];self.assertEqual(p['entry'],100.2)
        self.assertEqual(p['stop_loss'],97.2)
        self.assertEqual(p['tp1'],104.2)
        self.assertEqual(p['tp2'],107.2)
        self.assertEqual(p['order_idea'],'QUOTE_REFERENCE')
        self.assertEqual(p['signal_kind'],'REFERENCE')
        json.dumps(r,allow_nan=False)

    def test_skip_if_extended(self):
        # entry 100.2 (ask), stop 97.2 -> 1R = 3.0. The hour started (open of the 4th-last M15 candle) at `start`.
        def run(start, limit=1.5):
            m15,h1,h4=frames();row=m15.iloc[0].to_dict()
            m15=pd.DataFrame([dict(row,time=900*i,open=start if i==0 else 99.) for i in range(4)])
            cfg=dict(CFG,confluence=dict(CFG['confluence'],skip_extended_r=limit))
            return evaluate(m15,h1,h4,100.,100.2,.01,2,cfg,1850)
        r=run(95.0)                                     # moved 1.73R up in the hour > 1.5R
        self.assertIsNone(r['entry_plan']);self.assertFalse(r['qualified'])
        self.assertEqual((r['skipped']['reason'],r['skipped']['moved_r']),('EXTENDED_MOVE',1.73))
        self.assertIn('SKIP',r['reason'])
        self.assertIsNotNone(run(97.0)['entry_plan'])   # 1.07R: allowed
        self.assertIsNotNone(run(95.0,0)['entry_plan']) # switched off
        self.assertIsNone(run(95.0)['setup'])
        json.dumps(r,allow_nan=False)

    def test_live_test_agent_mirrors_the_dashboard_skip_setting(self):
        from dashboard_store import Store
        from live_test_bbma import dashboard_settings
        from live_test_confluence import LiveConfluence, ConfluenceScore
        import strategy_settings as ss
        with tempfile.TemporaryDirectory() as d:
            store=Store(Path(d)/'db.sqlite3')
            on=LiveConfluence.from_live_config(CFG,dashboard_settings(store,CFG),'XAUUSD')
            self.assertEqual(on.config['skip_extended_r'],1.5)               # default on
            cur=ss.load(store,CFG);cur['confluence']['skip_extended_r']=0;ss.save(store,cur)
            off=LiveConfluence.from_live_config(CFG,dashboard_settings(store,CFG),'XAUUSD')
            self.assertNotIn('skip_extended_r',off.config)                   # off = the agent as before
            self.assertNotEqual(on.config_id,off.config_id)
            self.assertTrue(on.label().endswith(' · skip 1.5R'))                    # told apart by name
            self.assertNotIn('skip',off.label())
        self.assertNotIn('skip_extended_r',ConfluenceScore.for_score(CFG,3).config)  # score test agents unchanged

    def test_live_test_agent_follows_the_pairs_own_hours(self):
        from dashboard_store import Store
        from live_test_bbma import dashboard_settings
        from live_test_confluence import LiveConfluence
        import strategy_settings as ss
        cfg = dict(CFG, tick_timestamp_offset_hours=2)
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d)/'db.sqlite3')
            before = LiveConfluence.from_live_config(cfg, dashboard_settings(store, cfg), 'XAUUSD')
            self.assertNotIn('entry_hours_utc', before.config)                     # no own hours = all hours, same id
            cur = ss.load(store, cfg); cur['confluence']['pair_hours'] = {'XAUUSD': {'start': '10:00', 'end': '19:00'}}
            ss.save(store, cur)
            a = LiveConfluence.from_live_config(cfg, dashboard_settings(store, cfg), 'XAUUSD')
            self.assertEqual(a.config['entry_hours_utc'], [8 * 60, 17 * 60])     # server UTC+2 -> 08:00-17:00 UTC
            self.assertIn('hours 08:00-17:00 UTC', a.label())
            self.assertNotEqual(a.config_id, before.config_id)
            other = LiveConfluence.from_live_config(cfg, dashboard_settings(store, cfg), 'EURUSD')
            self.assertNotIn('entry_hours_utc', other.config)
        day = 86400 * 20000
        self.assertTrue(a._in_hours(day + 9 * 3600)); self.assertFalse(a._in_hours(day + 18 * 3600))
        wrap = LiveConfluence({'entry_hours_utc': [22 * 60, 3 * 60]})
        self.assertTrue(wrap._in_hours(day + 23 * 3600)); self.assertTrue(wrap._in_hours(day + 2 * 3600))
        self.assertFalse(wrap._in_hours(day + 12 * 3600))

    def test_quant_skips_superseded_live_versions(self):
        from dashboard_store import Store
        from live_test import LiveTestEngine, CURRENT_KEY
        from live_test_confluence import LiveConfluence
        from quant_agent import registered_jobs
        with tempfile.TemporaryDirectory() as d:
            store=Store(Path(d)/'db.sqlite3');eng=LiveTestEngine(store)
            old=eng.register(LiveConfluence({'min_score':4}),'XAUUSD','PAUSED')
            new=eng.register(LiveConfluence({'min_score':4,'skip_extended_r':1.5}),'XAUUSD','RUNNING')
            self.assertEqual(len(registered_jobs(store,{'LIVE_CONFLUENCE'})),2)      # versions not known yet: both
            with store.connect() as db:
                db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)',(CURRENT_KEY,json.dumps([new.id])))
            jobs=registered_jobs(store,{'LIVE_CONFLUENCE'})
            self.assertEqual([f"{a.strategy_id}|{s}|{a.config_id}" for a,s in jobs],[new.id])
            self.assertNotEqual(old.id,new.id)

    def test_h4_direction_is_mandatory_even_when_other_indicators_align(self):
        m,h1,h4=frames();h4.loc[0,'close']=102.
        r=evaluate(m,h1,h4,100.,100.2,.01,2,CFG,1850)
        self.assertIsNone(r['condition']['side'])
        self.assertEqual(r['score'],0)
        self.assertIsNone(r['entry_plan'])

    def test_h1_alignment_is_mandatory_even_when_score_is_met(self):
        m,h1,h4=frames();h1.loc[0,'ema9']=100.   # H1 EMA9 below EMA21: H1 not aligned with the H4 BUY
        r=evaluate(m,h1,h4,100.,100.2,.01,2,CFG,1850)
        self.assertEqual(r['score'],4)
        self.assertFalse(r['qualified']);self.assertIsNone(r['entry_plan'])

    def test_minimum_three_includes_h4_as_one_factor(self):
        m,h1,h4=frames();m.loc[0,'rsi']=80.;m.loc[0,'macd']=0.
        self.assertEqual(evaluate(m,h1,h4,100.,100.2,.01,2,CFG,1850)['score'],3)
        h1.loc[0,'low']=90.
        r=evaluate(m,h1,h4,100.,100.2,.01,2,CFG,1850)
        self.assertEqual(r['score'],2);self.assertIsNone(r['entry_plan'])

    def test_rsi_boundaries_are_strict(self):
        for value in (40.,65.):
            m,h1,h4=frames();m.loc[0,'rsi']=value
            self.assertFalse(evaluate(m,h1,h4,100.,100.2,.01,2,CFG,1850)['factors'][2]['passed'])

    def test_short_uses_bid_and_mirrored_levels(self):
        m,h1,h4=frames();h4.loc[0,['close','ema50','ema200']]=[90.,95.,100.]
        h1.loc[0,['ema9','ema21','ema50','high']]=[97.,98.,99.,100.2]
        m.loc[0,['macd','macd_signal']]=[0.,1.]
        r=evaluate(m,h1,h4,100.,100.2,.01,2,CFG,1850)
        self.assertEqual(r['score'],5)
        self.assertEqual(r['entry_plan']['entry'],100.)
        self.assertEqual(r['entry_plan']['stop_loss'],103.)
        self.assertEqual(r['entry_plan']['tp1'],96.)

    def test_timestamp_normalization_and_once_per_m15_cache(self):
        now=20000
        def rates(sym,secs,start,count):
            end=(now//secs)*secs-(secs if start==1 else 0)
            n=300 if start else 1
            return [dict(time=end-(n-1-i)*secs+7200,open=100+i*.1,high=102+i*.1,
                         low=99+i*.1,close=101+i*.1) for i in range(n)]
        mt5=SimpleNamespace(terminal_info=lambda:SimpleNamespace(connected=True),symbol_select=lambda *_:True,
            symbol_info_tick=lambda _:SimpleNamespace(time=now+7200,bid=130.,ask=130.1),
            symbol_info=lambda _:SimpleNamespace(point=.01,digits=2),copy_rates_from_pos=rates,
            TIMEFRAME_H4=14400,TIMEFRAME_H1=3600,TIMEFRAME_M15=900)
        with tempfile.TemporaryDirectory() as td:
            cfg=dict(CFG,tick_timestamp_offset_hours=2,bar_timestamp_offset_hours=2)
            runner=Runner(cfg,Path(td)/'state.json')
            a=runner.check(mt5,'XAUUSD',now)
            b=runner.check(mt5,'XAUUSD',now+1)
            self.assertTrue(a['new_analysis']);self.assertFalse(b['new_analysis'])
            self.assertEqual(a['analysis_utc'],b['analysis_utc'])
            self.assertEqual(a['analysis_id'],b['analysis_id'])
            self.assertEqual(a['entry_plan'],b['entry_plan'])
            # Cache survives restart without turning a historical quote into a new entry.
            self.assertFalse(Runner(cfg,Path(td)/'state.json').check(mt5,'XAUUSD',now+2)['new_analysis'])
            # The dashboard score decides qualification: default, then this pair's own score.
            self.assertEqual(a['min_score'],CFG['confluence']['min_score'])
            runner.c['min_score']=4
            c=runner.check(mt5,'XAUUSD',now+3)
            self.assertTrue(c['new_analysis']);self.assertEqual(c['min_score'],4)   # changed score re-analyses
            runner.pair_scores={'XAUUSD':5}
            d=runner.check(mt5,'XAUUSD',now+4)
            self.assertEqual(d['min_score'],5)
            self.assertEqual(d['qualified'],d['score']>=5)
            self.assertEqual(runner.score_for('EURUSD'),4)

if __name__=='__main__':unittest.main()
