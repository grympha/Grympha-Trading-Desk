"""Settings suggestions: what Live Test, the Quant Agent and Market Scout say about each live strategy.

Read-only report for the Settings page popups (GET /api/settings-advice). It never changes a setting
and never touches MT5 or the executor; the dashboard only pre-fills a field when the user presses
"Use", and the user still saves and confirms.

Sources, per strategy x pair x variant (BBMA setup / Confluence minimum score):
  * Live Test  - the forward record of the Live Test agents that simulate the live strategy on every
                 pair (LIVE_BBMA per setup, LIVE_CONFLUENCE and the CONFLUENCE_SCORE test agents,
                 LIVE_ORB). All versions of one agent slot are added up (a settings change starts a new
                 version and keeps the old trades). Where two agent types cover the same pair and score,
                 the one with more trades is used, never both (they take the same signals).
  * Quant      - the newest backtest of that slot (quant_results).
  * Scout      - Market Scout's latest regime and spread for the pair.
Promoted agents (Live Test agents trading live) get their own record, Quant result and Signal Agent grade.
"""
from __future__ import annotations

import json
import time

MIN_FORWARD = 10     # forward trades before Live Test is used to judge
MIN_QUANT = 30       # backtest trades before Quant is used to judge
WIDE_SPREAD_X = 2.5  # same threshold as Market Scout
SETUPS = ('CSA_REENTRY', 'MOMENTUM_REENTRY', 'MHV_REVERSAL')
SETUP_NAMES = {'CSA_REENTRY': 'CSA re-entry', 'MOMENTUM_REENTRY': 'Momentum re-entry', 'MHV_REVERSAL': 'MHV reversal'}
SETUP_KEYS = {'CSA_REENTRY': 'csa_reentry', 'MOMENTUM_REENTRY': 'momentum_reentry', 'MHV_REVERSAL': 'mhv'}
GROUPS = {'LIVE_BBMA': 'BBMA', 'LIVE_CONFLUENCE': 'CONFLUENCE', 'CONFLUENCE_SCORE': 'CONFLUENCE', 'LIVE_ORB': 'ORB'}
REGIME_NAMES = {'CRISIS': 'Crisis', 'TRENDING': 'Trending', 'HIGH_VOL': 'High vol',
                'MEAN_REVERTING': 'Mean reverting', 'MIXED': 'Mixed'}


def _variant(strategy_id, config):
    if strategy_id == 'LIVE_BBMA':
        return config.get('setup')
    if strategy_id in ('LIVE_CONFLUENCE', 'CONFLUENCE_SCORE'):
        try:
            return int(config.get('min_score'))
        except (TypeError, ValueError):
            return None
    return None


def _rec(n, total):
    return dict(n=int(n), net_r=round(float(total), 3), avg_r=round(float(total) / n, 3) if n else None)


def _merge(slots):
    """{strategy_id: [n, net]} -> the record with the most trades (never adds different agent types)."""
    best = max(slots.items(), key=lambda kv: kv[1][0], default=None)
    return None if best is None or not best[1][0] else dict(_rec(*best[1]), source=best[0])


def _load(store):
    from live_test import VALID
    with store.connect() as db:
        def table(name):
            return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
        agents = [dict(r) for r in db.execute('SELECT id, strategy_id, symbol, config, status FROM live_test_agents')] \
            if table('live_test_agents') else []
        forward = {r['agent_id']: (r['n'], r['net'] or 0.0) for r in db.execute(
            "SELECT agent_id, count(*) n, sum(json_extract(payload,'$.pnl_r')) net FROM live_test_trades "
            "WHERE json_extract(payload,'$.data_quality_status')=? GROUP BY agent_id", (VALID,))} \
            if table('live_test_trades') else {}
        quant = [dict(r) for r in db.execute(
            'SELECT agent_id, strategy_id, symbol, start, end, created, verdict, stats FROM quant_results')] \
            if table('quant_results') else []
        scout = None
        if table('market_scout'):
            row = db.execute('SELECT payload FROM market_scout WHERE id=1').fetchone()
            scout = json.loads(row['payload']) if row else None
        grades = {}
        if table('signal_feed'):
            for r in db.execute('SELECT agent_id, grade FROM signal_feed ORDER BY epoch'):
                grades[r['agent_id']] = r['grade']
        meta = {r['key']: r['value'] for r in db.execute(
            "SELECT key, value FROM meta WHERE key IN ('strategies','agent_execution','strategy_settings','disabled_pairs')")}
    return agents, forward, quant, scout, grades, {k: json.loads(v) for k, v in meta.items()}


def _scout_rows(scout):
    out = {}
    for r in (scout or {}).get('rows') or []:
        reg = (r.get('regime') or {}).get('label') if isinstance(r.get('regime'), dict) else r.get('regime')
        out[r['symbol']] = dict(regime=reg, regime_name=REGIME_NAMES.get(reg, reg or '—'),
                                spread_x=r.get('spread_x'), volatility=(r.get('volatility') or {}).get('regime'),
                                trend=(r.get('trend') or {}).get('label'), score=r.get('score'))
    return out


def _judge(fwd, qnt):
    """'both_neg' | 'both_pos' | 'disagree' | 'early' | None, from forward + backtest averages."""
    f_ok = fwd is not None and fwd['n'] >= MIN_FORWARD
    q_ok = qnt is not None and qnt['n'] >= MIN_QUANT
    if f_ok and q_ok:
        if fwd['avg_r'] < 0 and qnt['avg_r'] < 0:
            return 'both_neg'
        if fwd['avg_r'] > 0 and qnt['avg_r'] > 0:
            return 'both_pos'
        return 'disagree'
    if fwd is not None and 0 < fwd['n'] < MIN_FORWARD:
        return 'early'
    return None


def _n(n):
    return f"{n} forward trade{'' if n == 1 else 's'}"


def _r(v):
    return '—' if v is None else f"{v:+.2f}R"


def _pair_tips(group, pairs, scout, live_symbols):
    tips, both_neg, both_pos = [], [], []
    for sym in sorted(pairs):
        p = pairs[sym]
        j = _judge(p.get('forward'), p.get('quant'))
        if j == 'both_neg':
            both_neg.append(sym)
        elif j == 'both_pos':
            both_pos.append(sym)
    if both_neg:
        tips.append(dict(sources=['LIVE_TEST', 'QUANT'],
                         text='Negative in both the forward record and the backtest: ' + ', '.join(
                             f"{s} ({_r(pairs[s]['forward']['avg_r'])} over {pairs[s]['forward']['n']}, backtest {_r(pairs[s]['quant']['avg_r'])})"
                             for s in both_neg) + '. Consider leaving them unticked.',
                         actions=[dict(kind='pair_off', symbol=s) for s in both_neg]))
    if both_pos:
        tips.append(dict(sources=['LIVE_TEST', 'QUANT'],
                         text='Positive in both: ' + ', '.join(
                             f"{s} ({_r(pairs[s]['forward']['avg_r'])} forward, {_r(pairs[s]['quant']['avg_r'])} backtest)"
                             for s in both_pos) + '.'))
    warn = [s for s in sorted(live_symbols) if s in scout and (
        scout[s]['regime'] == 'CRISIS' or (scout[s]['spread_x'] or 0) >= WIDE_SPREAD_X)]
    if warn:
        tips.append(dict(sources=['SCOUT'], text='Right now: ' + ', '.join(
            f"{s} {'is in Crisis' if scout[s]['regime'] == 'CRISIS' else ''}"
            f"{' and ' if scout[s]['regime'] == 'CRISIS' and (scout[s]['spread_x'] or 0) >= WIDE_SPREAD_X else ''}"
            f"{'has a spread ' + format(scout[s]['spread_x'], '.1f') + '× usual' if (scout[s]['spread_x'] or 0) >= WIDE_SPREAD_X else ''}"
            for s in warn) + '.'))
    return tips


def build(store, now=None) -> dict:
    now = time.time() if now is None else now
    try:
        agents, forward, quant, scout, grades, meta = _load(store)
    except Exception as exc:   # a missing table on a fresh desk must not break the Settings page
        return dict(status='ERROR', error=str(exc), generated_epoch=now, strategies={}, agents={}, scout={})
    by_id = {a['id']: a for a in agents}
    configs = {}
    for a in agents:
        try:
            configs[a['id']] = json.loads(a['config'] or '{}')
        except ValueError:
            configs[a['id']] = {}

    # ---- forward + quant per (group, symbol, variant), keeping agent types apart until _merge ----
    fwd_slots, q_best = {}, {}
    for a in agents:
        g = GROUPS.get(a['strategy_id'])
        if not g:
            continue
        n, net = forward.get(a['id'], (0, 0.0))
        key = (g, a['symbol'], _variant(a['strategy_id'], configs[a['id']]))
        slot = fwd_slots.setdefault(key, {}).setdefault(a['strategy_id'], [0, 0.0])
        slot[0] += n
        slot[1] += net
    for q in quant:
        g = GROUPS.get(q['strategy_id'])
        if not g:
            continue
        cfg = configs.get(q['agent_id'])
        if cfg is None:   # agent no longer registered: its variant is unknown, skip
            continue
        key = (g, q['symbol'], _variant(q['strategy_id'], cfg))
        try:
            st = json.loads(q['stats'] or '{}')
        except ValueError:
            continue
        rec = dict(n=int(st.get('trades') or 0), avg_r=st.get('avg_r'), net_r=st.get('net_r'),
                   verdict=q['verdict'], days=round(((q['end'] or 0) - (q['start'] or 0)) / 86400),
                   created=q['created'], source=q['strategy_id'])
        old = q_best.get(key)
        # newest backtest per slot; between agent types for the same slot, the larger sample
        if old is None or (old['source'] == rec['source'] and (rec['created'] or 0) > (old['created'] or 0)) \
                or (old['source'] != rec['source'] and rec['n'] > old['n']):
            q_best[key] = rec
    rec_of = lambda key: (_merge(fwd_slots.get(key, {})) if fwd_slots.get(key) else None, q_best.get(key))

    def total(group, variant, symbols):
        n = net = qn = qnet = 0
        for s in symbols:
            f, q = rec_of((group, s, variant))
            if f:
                n += f['n']; net += f['net_r']
            if q and q['avg_r'] is not None:
                qn += q['n']; qnet += q['avg_r'] * q['n']
        return (dict(_rec(n, net)) if n else None), (dict(n=qn, avg_r=round(qnet / qn, 3)) if qn else None)

    sc = _scout_rows(scout)
    strategies_cfg = meta.get('strategies') or {}
    off = meta.get('disabled_pairs') or {}   # pairs switched off per strategy: tips skip them
    out = {}

    # ---- BBMA: per setup and per pair (pair = all setups together) ----
    bb_syms = sorted({k[1] for k in fwd_slots if k[0] == 'BBMA'} | {k[1] for k in q_best if k[0] == 'BBMA'})
    setups = {}
    for su in SETUPS:
        f, q = total('BBMA', su, bb_syms)
        setups[su] = dict(name=SETUP_NAMES[su], key=SETUP_KEYS[su], forward=f, quant=q, verdict=_judge(f, q))
    bb_pairs = {}
    for s in bb_syms:
        n = net = qn = qnet = 0
        for su in SETUPS:
            f, q = rec_of(('BBMA', s, su))
            if f:
                n += f['n']; net += f['net_r']
            if q and q['avg_r'] is not None:
                qn += q['n']; qnet += q['avg_r'] * q['n']
        bb_pairs[s] = dict(forward=_rec(n, net) if n else None,
                           quant=dict(n=qn, avg_r=round(qnet / qn, 3)) if qn else None)
    bb_tips = []
    for su, v in setups.items():
        j = v['verdict']
        if j == 'both_pos':
            bb_tips.append(dict(sources=['LIVE_TEST', 'QUANT'], text=f"{v['name']}: {_r(v['forward']['avg_r'])} over {_n(v['forward']['n'])}, and the backtest agrees ({_r(v['quant']['avg_r'])})."))
        elif j == 'both_neg':
            bb_tips.append(dict(sources=['LIVE_TEST', 'QUANT'], text=f"{v['name']}: negative forward ({_r(v['forward']['avg_r'])} over {v['forward']['n']}) and in the backtest ({_r(v['quant']['avg_r'])}). Consider switching it off.",
                                actions=[dict(kind='setup_off', setup=v['key'])]))
        elif j == 'disagree':
            bb_tips.append(dict(sources=['LIVE_TEST', 'QUANT'], text=f"{v['name']}: forward {_r(v['forward']['avg_r'])} vs backtest {_r(v['quant']['avg_r'])}. They disagree, so keep watching before changing it."))
        elif v['quant'] and v['quant']['n'] >= MIN_QUANT and not (v['forward'] and v['forward']['n'] >= MIN_FORWARD):
            bb_tips.append(dict(sources=['QUANT'], text=f"{v['name']}: backtest {_r(v['quant']['avg_r'])} over {v['quant']['n']} trades; the forward record is too short to judge yet."))
    bb_live = [s for s in (strategies_cfg.get('BBMA') or {}).get('symbols') or bb_syms if s not in (off.get('BBMA') or [])]
    bb_tips += _pair_tips('BBMA', {s: v for s, v in bb_pairs.items() if s in bb_live}, sc, bb_live)
    out['BBMA'] = dict(setups=setups, pairs=bb_pairs, tips=bb_tips)

    # ---- Confluence: per score and per pair x score ----
    cf_syms = sorted({k[1] for k in fwd_slots if k[0] == 'CONFLUENCE'} | {k[1] for k in q_best if k[0] == 'CONFLUENCE'})
    scores = {}
    for n_ in (3, 4, 5):
        f, q = total('CONFLUENCE', n_, cf_syms)
        scores[str(n_)] = dict(forward=f, quant=q, verdict=_judge(f, q),
                               pairs_positive=sum(1 for s in cf_syms if (rec_of(('CONFLUENCE', s, n_))[1] or {}).get('avg_r') is not None
                                                  and rec_of(('CONFLUENCE', s, n_))[1]['avg_r'] > 0),
                               pairs_tested=sum(1 for s in cf_syms if (rec_of(('CONFLUENCE', s, n_))[1] or {}).get('n')))
    cf_pairs, cf_tips, per_pair_best = {}, [], []
    cf_live = set((strategies_cfg.get('CONFLUENCE') or {}).get('symbols') or cf_syms) - set(off.get('CONFLUENCE') or [])   # pairs the live strategy trades
    for s in cf_syms:
        row = {}
        best = None
        for n_ in (3, 4, 5):
            f, q = rec_of(('CONFLUENCE', s, n_))
            row[str(n_)] = dict(forward=f, quant=q)
            # suggested score: positive backtest with enough trades, not contradicted by a judged forward record
            if q and q['avg_r'] is not None and q['n'] >= MIN_QUANT and q['avg_r'] > 0 and \
                    not (f and f['n'] >= MIN_FORWARD and f['avg_r'] < 0):
                if best is None or q['avg_r'] > best[1]:
                    best = (n_, q['avg_r'])
        all_f = [r['forward'] for r in row.values() if r['forward']]
        fn = sum(x['n'] for x in all_f)
        cf_pairs[s] = dict(scores=row, suggested=best[0] if best else None,
                           forward=_rec(fn, sum(x['net_r'] for x in all_f)) if fn else None)
        if best and s in cf_live:
            per_pair_best.append((s, best[0], best[1]))
    q_rank = sorted(((k, v['quant']['avg_r']) for k, v in scores.items() if v['quant'] and v['quant']['n'] >= MIN_QUANT),
                    key=lambda kv: -kv[1])
    if len(q_rank) >= 2:
        cf_tips.append(dict(sources=['QUANT'], text='Backtest average per trade by minimum score: ' + ', '.join(
            f"{k}/5 {_r(v)}" for k, v in sorted(q_rank)) + f". Best: {q_rank[0][0]}/5.",
            actions=[dict(kind='min_score', score=int(q_rank[0][0]))]))
    f_rank = [(k, v['forward']) for k, v in scores.items() if v['forward']]
    if f_rank:
        cf_tips.append(dict(sources=['LIVE_TEST'], text='Forward record by minimum score: ' + ', '.join(
            f"{k}/5 {_r(f['avg_r'])} over {f['n']}" + (' (too early)' if f['n'] < MIN_FORWARD else '') for k, f in sorted(f_rank)) + '.'))
    if per_pair_best:
        cf_tips.append(dict(sources=['QUANT', 'LIVE_TEST'], text='Pairs with a positive backtest score that the forward record does not contradict: ' + ', '.join(
            f"{s} {n_}/5 ({_r(v)})" for s, n_, v in per_pair_best) + '.',
            actions=[dict(kind='pair_score', symbol=s, score=n_) for s, n_, _ in per_pair_best]))
    none_pos = [s for s in cf_syms if s in cf_live and not cf_pairs[s]['suggested'] and any(
        (cf_pairs[s]['scores'][k]['quant'] or {}).get('n', 0) >= MIN_QUANT for k in ('3', '4', '5'))]
    if none_pos:
        cf_tips.append(dict(sources=['QUANT'], text='No score with a positive backtest on: ' + ', '.join(none_pos) + '.'))
    # pair on/off judged at the score each pair trades with today
    conf_now = (meta.get('strategy_settings') or {}).get('confluence') or {}
    default_score = int(conf_now.get('min_score') or 4)
    own = conf_now.get('pair_scores') or {}
    at_live = {}
    for s in cf_syms:
        n_ = str(int(own.get(s, default_score)))
        cf_pairs[s]['live_score'] = int(n_)
        at_live[s] = cf_pairs[s]['scores'].get(n_) or dict(forward=None, quant=None)
    cf_tips += _pair_tips('CONFLUENCE', {s: v for s, v in at_live.items() if s in cf_live}, sc, sorted(cf_live))
    out['CONFLUENCE'] = dict(scores=scores, pairs=cf_pairs, tips=cf_tips, default_score=default_score)

    # ---- ORB ----
    orb_pairs = {}
    for s in sorted({k[1] for k in fwd_slots if k[0] == 'ORB'} | {k[1] for k in q_best if k[0] == 'ORB'}):
        f, q = rec_of(('ORB', s, None))
        orb_pairs[s] = dict(forward=f, quant=q)
    orb_tips = []
    for s, p in orb_pairs.items():
        f, q = p['forward'], p['quant']
        if f:
            orb_tips.append(dict(sources=['LIVE_TEST'], text=f"{s}: {_r(f['avg_r'])} over {_n(f['n'])}" + (', too few to judge yet.' if f['n'] < MIN_FORWARD else '.')))
        if q:
            orb_tips.append(dict(sources=['QUANT'], text=f"{s}: backtest {_r(q['avg_r'])} over {q['n']} trades ({q['days']} days)."))
    orb_live = [s for s in (strategies_cfg.get('ORB') or {}).get('symbols') or list(orb_pairs) if s not in (off.get('ORB') or [])]
    orb_tips += _pair_tips('ORB', {s: v for s, v in orb_pairs.items() if s in orb_live}, sc, orb_live)
    out['ORB'] = dict(pairs=orb_pairs, tips=orb_tips)

    # ---- promoted agents (trading live) ----
    agent_out = {}
    for aid, info in (meta.get('agent_execution') or {}).items():
        a = by_id.get(aid)
        n, net = forward.get(aid, (0, 0.0))
        f = _rec(n, net) if n else None
        qr = next((q for q in quant if q['agent_id'] == aid), None)
        q = None
        if qr:
            try:
                st = json.loads(qr['stats'] or '{}')
                q = dict(n=int(st.get('trades') or 0), avg_r=st.get('avg_r'), verdict=qr['verdict'],
                         days=round(((qr['end'] or 0) - (qr['start'] or 0)) / 86400))
            except ValueError:
                q = None
        sym = info.get('symbol') or (a or {}).get('symbol')
        tips = []
        if f:
            tips.append(dict(sources=['LIVE_TEST'], text=f"{_r(f['avg_r'])} over {_n(f['n'])} on {sym}" + (', still a short record.' if f['n'] < MIN_FORWARD else '.')))
        else:
            tips.append(dict(sources=['LIVE_TEST'], text=f'No closed forward trades on {sym} yet.'))
        if q:
            tips.append(dict(sources=['QUANT'], text=f"Backtest {_r(q['avg_r'])} over {q['n']} trades ({q['days']} days) · {q['verdict']}."))
        g = grades.get(aid)
        if g:
            tips.append(dict(sources=['SIGNAL'], text=f"Signal Agent grade {g} on its latest entry."))
        s_row = sc.get(sym)
        if s_row:
            tips.append(dict(sources=['SCOUT'], text=f"{sym} is {s_row['regime_name']}" + (
                f", spread {s_row['spread_x']:.1f}× usual." if s_row['spread_x'] else '.')))
        agent_out[aid] = dict(label=info.get('label'), symbol=sym, strategy_id=info.get('strategy_id'),
                              ledger=info.get('ledger'), live_test_status=(a or {}).get('status', 'REMOVED'),
                              config=configs.get(aid), forward=f, quant=q, grade=g, tips=tips)

    return dict(status='OK', generated_epoch=now, min_forward=MIN_FORWARD, min_quant=MIN_QUANT,
                scout_epoch=(scout or {}).get('generated_epoch'), strategies=out, agents=agent_out, scout=sc)
