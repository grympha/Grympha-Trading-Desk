"""Pair-record gate replay runner: 12-month Quant replay of every live slot, then save verdicts.

READ-ONLY and simulated: it reads MT5 history through quant_agent.run and writes only the record_gate
tables. It runs as its own process (own MT5 connection, like quant_runner); one run at a time."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import record_gate
from live_test import VALID

ROOT = Path(__file__).resolve().parent
LOG = ROOT / 'reports' / 'record_gate_run.log'
STALE_LOG = 1800   # a run whose log is quiet this long is treated as gone
META_KEY = 'record_gate_job'
DAYS = 365

_lock = threading.Lock()
_proc = None


def rows_from_results(slots, results, now):
    """One row per slot that has a replay result. Results come back grouped by symbol, so they are
    matched on (strategy_id, symbol, config_id), never by position. R values go to the verdict sorted
    by entry_time (verdict itself does not sort)."""
    by = {(r['strategy_id'], r['symbol'], r['config_id']): r for r in results}
    rows = []
    for key, agent, base in slots:
        res = by.get((agent.strategy_id, base, agent.config_id))
        if res is None:
            continue
        # Same rule as quant_agent.summarise: only VALID trades count; pnl_r is None when risk was 0.
        trades = sorted((t for t in res.get('trades') or [] if t.get('data_quality_status') == VALID),
                        key=lambda t: t['entry_time'])
        days = (res['end'] - res['start']) / 86400
        v = record_gate.verdict([t.get('pnl_r') or 0.0 for t in trades], days)
        rows.append(dict(v, slot_key=key, strategy=agent.strategy_id, symbol=base,
                         setup=(agent.config or {}).get('setup', ''), config_id=agent.config_id,
                         start=res['start'], end=res['end'], created=now))
    return rows


def _set_error(store, message):
    record_gate._ensure(store)
    with store.connect() as db:
        if message is None:
            db.execute('DELETE FROM meta WHERE key=?', (record_gate.ERROR_KEY,))
        else:
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (record_gate.ERROR_KEY, json.dumps(str(message))))


def main(argv=None, mt5=None, run=None):
    p = argparse.ArgumentParser(description='Pair-record gate: 12-month replay of the live slots (simulated).')
    p.add_argument('--monthly', action='store_true', help='monthly run: may open proposals and apply held overrides')
    p.add_argument('--slots', help='comma-separated slot keys to replay (default: all)')
    p.add_argument('--db', default=str(ROOT / 'dashboard.sqlite3'))
    p.add_argument('--config', default=str(ROOT / 'config.json'))
    a = p.parse_args(argv)
    try:
        sys.stdout.reconfigure(errors='replace')
    except Exception:
        pass
    from dashboard_store import Store
    store = Store(a.db)
    opened = False
    try:
        cfg = json.loads(Path(a.config).read_text(encoding='utf-8-sig'))
        chosen = record_gate.slots(cfg, store)
        if a.slots:
            keep = {s.strip() for s in a.slots.split(',') if s.strip()}
            chosen = [s for s in chosen if s[0] in keep]
        if not chosen:
            raise RuntimeError('Nothing to replay: no matching slot.')
        if run is None:
            import quant_agent
            run = quant_agent.run
        if mt5 is None:
            import MetaTrader5 as mt5
            if not mt5.initialize(**({'path': cfg['terminal_path']} if cfg.get('terminal_path') else {})):
                raise RuntimeError('Cannot connect to MT5.')
            opened = True
        end = time.time()
        start = end - DAYS * 86400
        print(f'Record gate: {len(chosen)} slots, {DAYS} days. Read-only; no order is sent.', flush=True)
        from agent_management import planner
        results = run([(agent, base) for _, agent, base in chosen], start, end, cfg, mt5,
                      log=lambda m: print(m, flush=True), management=planner(store, cfg))
        if not results:
            raise RuntimeError('The replay returned no results.')
        rows = rows_from_results(chosen, results, time.time())
        changes = record_gate.save_run(store, rows, a.monthly, time.time())
        try:
            record_gate.queue_announce(store, changes)
        except Exception as exc:
            print(f'Announce skipped: {exc}', flush=True)
        _set_error(store, None)
        print(f'Saved {len(rows)} verdicts, {len(changes)} state changes.', flush=True)
        return 0
    except Exception as exc:
        print(f'FAILED: {exc}', flush=True)
        try:
            _set_error(store, str(exc) or type(exc).__name__)
        except Exception:
            pass
        return 1
    finally:
        if opened:
            mt5.shutdown()


# --------------------------------------------------------------------------- dashboard side
def _save(store, job):
    record_gate._ensure(store)
    with store.connect() as db:
        db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (META_KEY, json.dumps(job)))


def _load(store):
    record_gate._ensure(store)
    with store.connect() as db:
        row = db.execute('SELECT value FROM meta WHERE key=?', (META_KEY,)).fetchone()
    return json.loads(row[0]) if row else None


def _tail(n=12):
    try:
        return LOG.read_text(encoding='utf-8', errors='replace').splitlines()[-n:]
    except OSError:
        return []


def _progress(lines):
    done = total = None
    for line in lines:
        m = re.match(r'PROGRESS (\d+)/(\d+)$', line.strip())
        if m:
            done, total = int(m.group(1)), int(m.group(2))
    return done, total


def start(store, monthly, slots=None, now=None):
    """Start the replay process. RuntimeError if one is already running."""
    global _proc
    now = time.time() if now is None else now
    with _lock:
        if _proc is not None and _proc.poll() is None:
            raise RuntimeError('A record-gate run is already running')
        LOG.parent.mkdir(exist_ok=True)
        cmd = [sys.executable, '-u', str(ROOT / 'record_gate_runner.py')] + (['--monthly'] if monthly else []) \
            + (['--slots', ','.join(slots)] if slots else [])
        log = open(LOG, 'w', encoding='utf-8')
        try:
            _proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0,
                                     env=dict(os.environ, PYTHONIOENCODING='utf-8'))
        finally:
            log.close()
        job = dict(state='RUNNING', monthly=bool(monthly), slots=list(slots) if slots else None,
                   started=now, finished=None, pid=_proc.pid)
        _save(store, job)
        return job


def status(store, now=None):
    """The latest run (running or finished) with progress and the last log lines; None if never run."""
    global _proc
    now = time.time() if now is None else now
    with _lock:
        job = _load(store)
        if job is None:
            return None
        if job.get('state') == 'RUNNING':
            if _proc is not None and _proc.pid == job.get('pid'):
                rc = _proc.poll()
                if rc is not None:
                    job.update(state='DONE' if rc == 0 else 'FAILED', finished=now, exit_code=rc)
                    _save(store, job)
                    _proc = None
            else:
                # Not this process's run: another dashboard may own it (same database), or it ended while no one watched.
                if any(x.startswith('Saved ') for x in _tail(40)):
                    job.update(state='DONE', finished=now, exit_code=0)
                    _save(store, job)
                elif not (LOG.exists() and now - LOG.stat().st_mtime < STALE_LOG):
                    job.update(state='INTERRUPTED', finished=now)
                    _save(store, job)
        elif job.get('state') == 'INTERRUPTED' and any(x.startswith('Saved ') for x in _tail(40)) \
                and LOG.exists() and LOG.stat().st_mtime >= (job.get('started') or 0):
            job.update(state='DONE', exit_code=0)   # it finished; marked by an older dashboard that lost track of it
            _save(store, job)
    done, total = _progress(_tail(400))
    shown = [x for x in _tail() if not x.startswith('PROGRESS ')]
    return dict(job, progress_done=done, progress_total=total,
                elapsed=round((job.get('finished') or now) - job['started']), log=shown[-8:])


# --------------------------------------------------------------------------- schedule
PENDING_KEY = 'record_gate_pending'
BACKOFF = 6 * 3600
RECHECK_AFTER, RECHECK_WINDOW = 3600, 24 * 3600


def _meta(store, key, default=None):
    try:
        with store.connect() as db:
            row = db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else default
    except Exception:
        return default


def due(store, cfg, now, slots_fn=None):
    """(True, None) monthly run due; (True, [slot keys]) re-check of slots whose settings changed;
    else (False, None). Only meta record_gate_pending is written."""
    job = status(store) or {}
    if job.get('state') == 'RUNNING':
        return False, None
    if (job.get('state') in ('FAILED', 'INTERRUPTED') or job.get('exit_code') not in (None, 0))             and now - (job.get('finished') or 0) < BACKOFF:
        return False, None            # a failed replay is not retried for BACKOFF seconds
    d = datetime.fromtimestamp(now, timezone.utc)
    # Monthly: once per calendar month, in the first UTC weekend, or at the first chance after it (catch-up
    # when the PC was off that weekend or the run failed).
    if d.weekday() >= 5 or d.day > 7:
        last = _meta(store, record_gate.LAST_MONTHLY_KEY)
        ld = datetime.fromtimestamp(last, timezone.utc) if isinstance(last, (int, float)) else None
        if ld is None or (ld.year, ld.month) != (d.year, d.month):
            return True, None
    record_gate._ensure(store)
    with store.connect() as db:
        stored = {r[0]: r[1] for r in db.execute('SELECT slot_key, config_id FROM record_gate')}
    changed = [k for k, agent, _ in (slots_fn or record_gate.slots)(cfg, store)
               if k in stored and stored[k] != agent.config_id]
    pending = _meta(store, PENDING_KEY, {})
    pending = pending if isinstance(pending, dict) else {}
    fresh = {k: pending.get(k, now) for k in changed}
    if fresh != pending:
        with store.connect() as db:
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (PENDING_KEY, json.dumps(fresh)))
    keys = [k for k in changed if RECHECK_AFTER <= now - fresh[k] < RECHECK_WINDOW]
    return (True, keys) if keys else (False, None)


if __name__ == '__main__':
    sys.exit(main())
