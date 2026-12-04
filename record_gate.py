"""Pair-record gate: monthly verdict per strategy x pair x setup, and the approval state machine.

Pure storage and rules; the replay runner, runtime check and dashboard panel live elsewhere."""
from datetime import datetime, timezone

MIN_TRADES = 30
MIN_DAYS = 182
MODES = ('OFF', 'SHADOW', 'ON')
DEFAULT_MODE = 'SHADOW'
MODE_KEY, LAST_MONTHLY_KEY, ERROR_KEY = 'record_gate_mode', 'record_gate_last_monthly', 'record_gate_error'
PROPOSED = ('PROPOSED_BLOCK', 'PROPOSED_UNBLOCK')

SCHEMA = '''CREATE TABLE IF NOT EXISTS record_gate(
  slot_key TEXT PRIMARY KEY, strategy TEXT, symbol TEXT, setup TEXT, config_id TEXT, start REAL, end REAL,
  trades INT, net_r REAL, h1_r REAL, h2_r REAL, verdict TEXT, created REAL);
CREATE TABLE IF NOT EXISTS record_gate_state(
  slot_key TEXT PRIMARY KEY, state TEXT, since REAL, override_until REAL, note TEXT);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
'''


def _ensure(store):
    with store.connect() as db:
        db.executescript(SCHEMA)


def slot_key(strategy_id, symbol, setup):
    return f"{strategy_id}|{symbol}|{setup or ''}"


def slots(cfg, store):
    """[(slot_key, agent, base_symbol)]: the live strategies on their live pairs (never the Live-Test-only
    extra pairs) plus every Live Test agent switched on for live trading, rebuilt from its saved config."""
    import json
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
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (LAST_MONTHLY_KEY, str(now)))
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
        db.execute('UPDATE record_gate_state SET state=?, since=?, override_until=? WHERE slot_key=?',
                   (new, now, override, slot_key))
    return new


def mode(store):
    _ensure(store)
    with store.connect() as db:
        row = db.execute('SELECT value FROM meta WHERE key=?', (MODE_KEY,)).fetchone()
    return row['value'] if row and row['value'] in MODES else DEFAULT_MODE


def set_mode(store, value):
    if value not in MODES:
        raise ValueError(f'mode must be one of {MODES}')
    _ensure(store)
    with store.connect() as db:
        db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (MODE_KEY, value))


def view(store):
    _ensure(store)
    with store.connect() as db:
        rows = db.execute('SELECT g.*, s.state, s.since, s.override_until, s.note FROM record_gate g '
                          'LEFT JOIN record_gate_state s ON s.slot_key=g.slot_key ORDER BY g.slot_key').fetchall()
    return [dict(r) for r in rows]
