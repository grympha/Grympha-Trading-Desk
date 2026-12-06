"""Pair-record gate: monthly verdict per strategy x pair x setup, and the approval state machine.

Pure storage and rules; the replay runner, runtime check and dashboard panel live elsewhere."""
import json
import time
from datetime import datetime, timezone

MIN_TRADES = 30
MIN_DAYS = 182
MODES = ('OFF', 'SHADOW', 'ON')
DEFAULT_MODE = 'SHADOW'
MODE_KEY, LAST_MONTHLY_KEY, ERROR_KEY = 'record_gate_mode', 'record_gate_last_monthly', 'record_gate_error'
CHECK_ERROR_KEY = 'record_gate_check_error'   # runtime check failures; ERROR_KEY belongs to the replay runner
PROPOSED = ('PROPOSED_BLOCK', 'PROPOSED_UNBLOCK')

SCHEMA = '''CREATE TABLE IF NOT EXISTS record_gate(
  slot_key TEXT PRIMARY KEY, strategy TEXT, symbol TEXT, setup TEXT, config_id TEXT, start REAL, end REAL,
  trades INT, net_r REAL, h1_r REAL, h2_r REAL, verdict TEXT, created REAL);
CREATE TABLE IF NOT EXISTS record_gate_state(
  slot_key TEXT PRIMARY KEY, state TEXT, since REAL, override_until REAL, note TEXT);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
'''


_ready = set()


def _ensure(store):
    key = str(getattr(store, 'path', id(store)))
    if key in _ready:
        return
    with store.connect() as db:
        db.executescript(SCHEMA)
    _ready.add(key)


def slot_key(strategy_id, symbol, setup):
    return f"{strategy_id}|{symbol}|{setup or ''}"


def slots(cfg, store):
    """[(slot_key, agent, base_symbol)]: the live strategies on their live pairs (never the Live-Test-only
    extra pairs) plus every Live Test agent switched on for live trading, rebuilt from its saved config."""
    import agent_execution
    import live_test
    cfg = cfg or {}
    live_pairs = set(cfg.get('symbols') or []) | set((cfg.get('confluence') or {}).get('symbols') or []) \
        | set((cfg.get('orb') or {}).get('symbols') or [])
    extra = set(live_test.live_test_extra_symbols(cfg)) - live_pairs
    out, seen = [], set()

    def add(agent, base):
        key = slot_key(agent.strategy_id, base, (agent.config or {}).get('setup', ''))
        if key not in seen:
            seen.add(key)
            out.append((key, agent, base))

    for agent, base in live_test.live_strategy_agents(cfg, store):
        if base not in extra:
            add(agent, base)
    enabled = agent_execution.load(store)
    if enabled:
        with store.connect() as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            rows = db.execute('SELECT id, strategy_id, symbol, config_id, config FROM live_test_agents').fetchall() \
                if 'live_test_agents' in tables else []
        for r in rows:
            if r['id'] not in enabled:
                continue
            try:
                agent = live_test.build_agent(r['strategy_id'], json.loads(r['config'] or '{}'))
            except Exception:
                agent = None
            if agent is not None:
                add(agent, r['symbol'])
    return out


def verdict(r_values, covered_days):
    r = [float(x) for x in r_values]
    n = len(r)
    h1, h2 = sum(r[:n // 2]), sum(r[n // 2:])
    net = sum(r)
    if n < MIN_TRADES or covered_days < MIN_DAYS:
        v = 'TOO_FEW'
    elif net < 0 and h1 < 0 and h2 < 0:
        v = 'LOSING'
    else:
        v = 'OK'
    return {'verdict': v, 'trades': n, 'net_r': net, 'h1_r': h1, 'h2_r': h2}


def transition(state, verdict, monthly, override_until, now):
    """Next state. A rejected proposal is held until the next monthly run past override_until."""
    state = state or 'ALLOWED'
    held = override_until is not None and (not monthly or now < override_until)
    if verdict == 'LOSING':
        if state == 'ALLOWED':
            return 'ALLOWED' if held else 'PROPOSED_BLOCK'
        if state == 'PROPOSED_UNBLOCK':
            return 'BLOCKED'
        return state
    if state == 'PROPOSED_BLOCK':
        return 'ALLOWED'
    if state == 'BLOCKED':
        return 'BLOCKED' if held else 'PROPOSED_UNBLOCK'
    return state


def _next_month_start(now):
    d = datetime.fromtimestamp(now, timezone.utc)
    y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
    return datetime(y, m, 1, tzinfo=timezone.utc).timestamp()


def save_run(store, rows, monthly, now):
    """Upsert verdicts and apply the state machine in one transaction. Returns the state changes."""
    _ensure(store)
    changes = []
    with store.connect() as db:
        for r in rows:
            key = r.get('slot_key') or slot_key(r['strategy'], r['symbol'], r.get('setup'))
            v = r['verdict']
            db.execute('INSERT OR REPLACE INTO record_gate VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       (key, r['strategy'], r['symbol'], r.get('setup'), r.get('config_id'), r.get('start'),
                        r.get('end'), r.get('trades'), r.get('net_r'), r.get('h1_r'), r.get('h2_r'), v,
                        r.get('created', now)))
            st = db.execute('SELECT state, since, override_until, note FROM record_gate_state WHERE slot_key=?',
                            (key,)).fetchone()
            old = st['state'] if st else None
            override = st['override_until'] if st else None
            new = transition(old, v, monthly, override, now)
            if monthly and override is not None and now >= override:
                override = None
            if new in PROPOSED and new != old:
                override = None
            if st is None or new != old or override != st['override_until']:
                db.execute('INSERT OR REPLACE INTO record_gate_state VALUES (?,?,?,?,?)',
                           (key, new, now if (st is None or new != old) else st['since'], override,
                            st['note'] if st else None))
            if new != old:
                changes.append({'slot_key': key, 'old': old, 'new': new})
        if monthly:
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (LAST_MONTHLY_KEY, json.dumps(now)))
    return changes


def decide(store, slot_key, approve, now):
    _ensure(store)
    with store.connect() as db:
        st = db.execute('SELECT state FROM record_gate_state WHERE slot_key=?', (slot_key,)).fetchone()
        if not st or st['state'] not in PROPOSED:
            raise ValueError(f'{slot_key} has no pending proposal')
        block = st['state'] == 'PROPOSED_BLOCK'
        if approve:
            new, override = ('BLOCKED' if block else 'ALLOWED'), None
        else:
            new, override = ('ALLOWED' if block else 'BLOCKED'), _next_month_start(now)
        db.execute('UPDATE record_gate_state SET state=?, since=?, override_until=?, note=NULL WHERE slot_key=?',
                   (new, now, override, slot_key))
    return new


MANUAL = 'MANUAL'                 # record_gate_state.note of a slot the user set by hand
MANUAL_HOLD = 32503680000.0       # override_until of a manual setting: the monthly check never changes it


def manual(store, slot_key, action, now):
    """The user's own choice for a slot, at any time: 'block' / 'unblock' hold BLOCKED / ALLOWED until the
    user picks 'auto', which hands the slot back to the monthly check (state kept until the next run)."""
    if action not in ('block', 'unblock', 'auto'):
        raise ValueError('action must be block, unblock or auto')
    _ensure(store)
    with store.connect() as db:
        known = db.execute('SELECT 1 FROM record_gate WHERE slot_key=? UNION SELECT 1 FROM record_gate_state '
                           'WHERE slot_key=?', (slot_key, slot_key)).fetchone()
        if not known:
            raise ValueError(f'{slot_key} is not a validator slot')
        st = db.execute('SELECT state, since FROM record_gate_state WHERE slot_key=?', (slot_key,)).fetchone()
        old = st['state'] if st else 'ALLOWED'
        if action == 'auto':
            state, override, note = old, None, None
        else:
            state, override, note = ('BLOCKED' if action == 'block' else 'ALLOWED'), MANUAL_HOLD, MANUAL
        since = now if (st is None or state != old) else st['since']
        db.execute('INSERT OR REPLACE INTO record_gate_state VALUES (?,?,?,?,?)', (slot_key, state, since, override, note))
    return state


def mode(store):
    _ensure(store)
    with store.connect() as db:
        row = db.execute('SELECT value FROM meta WHERE key=?', (MODE_KEY,)).fetchone()
    raw = row['value'] if row else None
    try:
        value = json.loads(raw) if isinstance(raw, str) else None
    except ValueError:
        value = raw
    return value if isinstance(value, str) and value in MODES else DEFAULT_MODE


def set_mode(store, value):
    if value not in MODES:
        raise ValueError(f'mode must be one of {MODES}')
    _ensure(store)
    with store.connect() as db:
        db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (MODE_KEY, json.dumps(value)))


def view(store):
    _ensure(store)
    with store.connect() as db:
        rows = db.execute('SELECT g.*, s.state, s.since, s.override_until, s.note FROM record_gate g '
                          'LEFT JOIN record_gate_state s ON s.slot_key=g.slot_key ORDER BY g.slot_key').fetchall()
    return [dict(r) for r in rows]


LIVE_IDS = {'BBMA': 'LIVE_BBMA', 'CONFLUENCE': 'LIVE_CONFLUENCE', 'ORB': 'LIVE_ORB'}
LIVE_LABELS = {'BBMA': 'BBMA', 'CONFLUENCE': 'Confluence', 'ORB': 'ORB'}
SETUP_LABELS = {'CSA_REENTRY': 'CSA re-entry', 'MOMENTUM_REENTRY': 'Momentum re-entry', 'MHV_REVERSAL': 'MHV reversal'}


def _signal_slot(store, signal, bases):
    """(strategy_id, base_symbol, setup, label) for a signal, or None when it is not a gated pair."""
    import agent_execution
    symbol = signal.get('symbol') or ''
    if agent_execution.is_agent(signal.get('strategy')):
        agent_id = signal.get('agent_id') or ''
        parts = agent_id.split('|')
        strategy_id = parts[0]
        base = parts[1] if len(parts) > 1 else ''
        setup = ''
        with store.connect() as db:
            has = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='live_test_agents'").fetchone()
            r = db.execute('SELECT symbol, config FROM live_test_agents WHERE id=?', (agent_id,)).fetchone() if has else None
        if r:
            base = r['symbol'] or base
            setup = (json.loads(r['config'] or '{}') or {}).get('setup', '') or ''
        return (strategy_id, base, setup, signal.get('agent_label') or strategy_id) if base else None
    matches = [b for b in bases if b and symbol.startswith(b)]
    strategy = signal.get('strategy')
    if not matches or strategy not in LIVE_IDS:
        return None
    base = max(matches, key=len)
    setup = (signal.get('setup') or '') if strategy == 'BBMA' else ''
    label = LIVE_LABELS[strategy] + (f' {SETUP_LABELS.get(setup, setup)}' if setup else '')
    return LIVE_IDS[strategy], base, setup, label


def bases_from_cfg(cfg):
    """Base symbols a live signal's broker symbol may start with: live pairs, Confluence pairs, gold."""
    cfg = cfg or {}
    return sorted(set(cfg.get('symbols') or []) | set((cfg.get('confluence') or {}).get('symbols') or []) | {'XAUUSD'})


def _clear_check_error(store):
    """Drop a stale runtime-check error; writes only when one is set."""
    try:
        with store.connect() as db:
            if db.execute('SELECT 1 FROM meta WHERE key=?', (CHECK_ERROR_KEY,)).fetchone():
                db.execute('DELETE FROM meta WHERE key=?', (CHECK_ERROR_KEY,))
    except Exception:
        pass


def check(store, signal, cfg):
    """Runtime decision for one real-account entry: {'action': allow|shadow|block, 'slot_key', 'note'[, 'error']}.
    Read-only and fail-open: it never raises and never touches an order. `cfg` is the bot config (bases are
    derived inside the fail-open path). Failures go to meta record_gate_check_error until a check succeeds."""
    try:
        result = _decide(store, signal, bases_from_cfg(cfg))
        _clear_check_error(store)
        return result
    except Exception as exc:
        try:
            _ensure(store)
            with store.connect() as db:
                db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)',
                           (CHECK_ERROR_KEY, json.dumps({'message': str(exc) or type(exc).__name__, 'time': time.time()})))
        except Exception:
            pass
        return {'action': 'allow', 'slot_key': None, 'note': '', 'error': str(exc)}


def _decide(store, signal, bases):
    if True:
        m = mode(store)
        if m == 'OFF':
            return {'action': 'allow', 'slot_key': None, 'note': ''}
        found = _signal_slot(store, signal, bases)
        if not found:
            return {'action': 'allow', 'slot_key': None, 'note': ''}
        strategy_id, base, setup, label = found
        key = slot_key(strategy_id, base, setup)
        with store.connect() as db:
            st = db.execute('SELECT state, since, note FROM record_gate_state WHERE slot_key=?', (key,)).fetchone()
            rec = db.execute('SELECT net_r, verdict FROM record_gate WHERE slot_key=?', (key,)).fetchone() if st else None
        state = st['state'] if st else None
        if state in ('BLOCKED', 'PROPOSED_UNBLOCK'):
            action = 'block' if m == 'ON' else 'shadow'
        elif state == 'PROPOSED_BLOCK':
            action = 'shadow'
        else:
            return {'action': 'allow', 'slot_key': key, 'note': ''}
        date = datetime.fromtimestamp(st['since'] or 0, timezone.utc).strftime('%Y-%m-%d')
        sym = signal.get('symbol')
        if st['note'] == MANUAL:
            note = (f"Validator: {label} {sym} blocked by hand since {date}."
                    + ('' if action == 'block' else ' Not enforced (Shadow).'))
        elif state == 'PROPOSED_BLOCK':
            note = f"Validator: {label} {sym} has a proposed block waiting for your approval; not enforced yet."
        elif state == 'PROPOSED_UNBLOCK':
            note = f"Validator: {label} {sym} is blocked; an unblock is waiting for your approval."
        elif rec and rec['verdict'] == 'LOSING' and rec['net_r'] is not None:
            tail = f"Approved block since {date}." if action == 'block' else f"Block approved {date}; not enforced (Shadow)."
            note = f"Validator: {label} {sym} lost {float(rec['net_r']):+.1f}R over 12 months (both halves negative). {tail}"
        else:
            note = (f"Validator: {label} {sym} is blocked (approved {date}); its latest replay is "
                    f"{(rec['verdict'] if rec else None) or 'missing'}.")
        return {'action': action, 'slot_key': key, 'note': note}


# --------------------------------------------------------------------------- dashboard and Telegram helpers
ANNOUNCE_KEY, SEEN_KEY = 'record_gate_announce', 'record_gate_seen'


def _meta_get(store, key, default=None):
    try:
        with store.connect() as db:
            row = db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else default
    except Exception:
        return default


def _meta_set(store, key, value):
    with store.connect() as db:
        if value is None:
            db.execute('DELETE FROM meta WHERE key=?', (key,))
        else:
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (key, json.dumps(value)))


def _tables(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


WINDOW = 366 * 86400      # the panel looks back one year, like the replay


def shadow_tally(store, now=None):
    """Real entries the gate would have stopped (execution rows marked action 'shadow'): how many, and their
    realised R so far (realised money / the order's estimated risk; open trades are not counted yet)."""
    n, total = 0, 0.0
    since = (time.time() if now is None else now) - WINDOW
    try:
        with store.connect() as db:
            if 'demo_orders' not in _tables(db):
                return {'would_block': 0, 'r': 0.0}
            rows = db.execute("SELECT payload FROM demo_orders WHERE created>? AND payload LIKE '%\"shadow\"%'",
                              (since,)).fetchall()
        for row in rows:
            try:
                p = json.loads(row[0])
            except ValueError:
                continue
            if (p.get('record_gate') or {}).get('action') != 'shadow':
                continue
            n += 1
            loss = (p.get('risk') or {}).get('estimated_loss')
            if p.get('realised') is not None and loss:
                total += float(p['realised']) / float(loss)
    except Exception:
        pass
    return {'would_block': n, 'r': total}


def forward_records(store, rows, now=None):
    """{slot_key: {'trades', 'net_r'}}: the same slot's forward Live Test trades (information only)."""
    out = {}
    try:
        with store.connect() as db:
            tables = _tables(db)
            if 'live_test_trades' not in tables:
                return out
            agents = db.execute('SELECT id, config FROM live_test_agents').fetchall() if 'live_test_agents' in tables else []
            trades = db.execute('SELECT agent_id, payload FROM live_test_trades WHERE closed_epoch>?',
                                ((time.time() if now is None else now) - WINDOW,)).fetchall()
        setups = {}
        for a in agents:
            try:
                setups[a['id']] = (json.loads(a['config'] or '{}') or {}).get('setup', '') or ''
            except ValueError:
                setups[a['id']] = ''
        per_agent = {}
        for t in trades:
            try:
                p = json.loads(t['payload'])
            except ValueError:
                continue
            if p.get('data_quality_status') != 'OK':  # live_test.VALID
                continue
            n, r = per_agent.get(t['agent_id'], (0, 0.0))
            per_agent[t['agent_id']] = (n + 1, r + float(p.get('pnl_r') or 0))
        for g in rows:
            prefix = f"{g['strategy']}|{g['symbol']}|"
            n, r = 0, 0.0
            for aid, (an, ar) in per_agent.items():
                if aid.startswith(prefix) and (not g.get('setup') or setups.get(aid, '') == g['setup']):
                    n, r = n + an, r + ar
            out[g['slot_key']] = {'trades': n, 'net_r': r}
    except Exception:
        pass
    return out


def panel(store, status=None):
    """Everything the dashboard panel shows, in one dict."""
    rows = view(store)
    fwd = forward_records(store, rows)
    for g in rows:
        g['live_test'] = fwd.get(g['slot_key'], {'trades': 0, 'net_r': 0.0})
    err, src = _meta_get(store, ERROR_KEY), 'replay'
    if not err:
        ce = _meta_get(store, CHECK_ERROR_KEY)
        err, src = (ce.get('message') if isinstance(ce, dict) else ce), 'check'
    return {'mode': mode(store), 'rows': rows, 'job': status, 'error': err or None, 'error_source': src if err else None,
            'shadow': shadow_tally(store)}


def _label(strategy, setup):
    name = {v: LIVE_LABELS[k] for k, v in LIVE_IDS.items()}.get(strategy, strategy)
    return name + (f' {SETUP_LABELS.get(setup, setup)}' if setup else '')


def queue_announce(store, changes):
    """Remember the new proposals of a finished run so the bot can send one Telegram message."""
    new = [c for c in changes if c.get('new') in PROPOSED]
    if not new:
        return 0
    by_key = {g['slot_key']: g for g in view(store)}
    items = []
    for c in new:
        g = by_key.get(c['slot_key'])
        if g:
            items.append({'label': _label(g['strategy'], g['setup']), 'symbol': g['symbol'],
                          'old': c['old'] or 'ALLOWED', 'new': c['new'], 'net_r': g['net_r'] or 0.0})
    if items:
        _meta_set(store, ANNOUNCE_KEY, items)
    return len(items)


def take_announce(store):
    """The proposal message to send (or None); clears what it returned."""
    items = _meta_get(store, ANNOUNCE_KEY)
    if not items:
        return None
    _meta_set(store, ANNOUNCE_KEY, None)
    lines = [f"{i['label']} {i['symbol']}: {i['old']} \u2192 {i['new']} ({float(i['net_r']):+.1f}R)" for i in items]
    return f"\U0001F6E1 Validator monthly check: {len(items)} new proposals\n" + '\n'.join(lines)


def blocked_messages(store, now):
    """Telegram texts for new BLOCKED_RECORD entries: at most one per slot per UTC day (meta record_gate_seen).
    Always marks them seen, so switching the alert on later does not replay old blocks."""
    seen = _meta_get(store, SEEN_KEY, {})
    seen = seen if isinstance(seen, dict) else {}
    before = dict(seen)
    cursor = float(seen.get('_cursor') or now - 86400)
    today = datetime.fromtimestamp(now, timezone.utc).strftime('%Y-%m-%d')
    texts, newest = [], cursor
    with store.connect() as db:
        if 'demo_orders' not in _tables(db):
            return []
        rows = db.execute("SELECT created, symbol, payload FROM demo_orders WHERE status='BLOCKED_RECORD' "
                          "AND created>? ORDER BY created", (cursor,)).fetchall()
    for r in rows:
        newest = max(newest, r['created'])
        try:
            p = json.loads(r['payload'])
        except ValueError:
            continue
        key = (p.get('record_gate') or {}).get('slot_key') or r['symbol']
        if seen.get(key) == today:
            continue
        seen[key] = today
        texts.append('\U0001F6E1 ' + (p.get('note') or 'Validator blocked an entry on ' + r['symbol']))
    seen['_cursor'] = newest
    if seen != before:
        _meta_set(store, SEEN_KEY, seen)
    return texts
