"""External observer. Never restarts bots or touches MT5. When the bot dies without a clean stop, or stops
answering, it sends ONE Telegram alert (and one when a stalled bot answers again), because the bot's own
"stopped" message only goes out on a clean exit. Uses the launcher's Telegram settings and the dashboard's
'health' alert switch; never prints the token."""
import argparse,json,os,sqlite3,time
from pathlib import Path

def alive(pid):
    if os.name=='nt':
        import ctypes
        from ctypes import wintypes
        api=ctypes.WinDLL('kernel32',use_last_error=True)
        api.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];api.OpenProcess.restype=wintypes.HANDLE
        api.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)];api.CloseHandle.argtypes=[wintypes.HANDLE]
        handle=api.OpenProcess(0x1000,False,pid)
        if not handle:return False if ctypes.get_last_error()==87 else None
        code=wintypes.DWORD()
        try:return code.value==259 if api.GetExitCodeProcess(handle,ctypes.byref(code)) else None
        finally:api.CloseHandle(handle)
    try:os.kill(pid,0);return True
    except ProcessLookupError:return False
    except PermissionError:return None

def inspect(meta,pid_is_alive,session,timeout,now):
    if meta.get('health_session')!=session:return 'SUPERSEDED'
    shutdown=meta.get('health_shutdown') or {}
    if shutdown.get('session')==session:return 'BOT ERROR' if shutdown.get('error') else 'STOPPED'
    if meta.get('running') is False:return 'STOPPED'
    if pid_is_alive is False:return 'BOT EXITED'
    if now-meta.get('heartbeat',0)>timeout:return 'HEARTBEAT STALE'
    return 'WATCHING' if pid_is_alive else 'PROCESS STATE UNKNOWN'

ALERTS={'BOT EXITED':'\U0001F6D1 Grympha bot stopped unexpectedly (the process ended without a clean stop).\n'
                     'Trailing stops, live-agent copies and the Friday close are paused; broker SL/TP still protect open trades.\n'
                     'Start it again from the launcher.',
        'HEARTBEAT STALE':'\u26A0 Grympha bot is not responding (no heartbeat for over {t:.0f} s).\n'
                          'Trailing stops, live-agent copies and the Friday close are paused; broker SL/TP still protect open trades.\n'
                          'Check the bot window or restart it from the launcher.'}

def alert_text(status,last,timeout):
    """Telegram text for a status change, or None."""
    if status in ALERTS and status!=last:return ALERTS[status].format(t=timeout)
    if last=='HEARTBEAT STALE' and status=='WATCHING':return '\u2705 Grympha bot is responding again.'
    return None

def notify(meta,text,send=None):
    """Send one alert unless the dashboard's 'health' switch is off or Telegram is not set up. Never raises."""
    try:
        if (meta.get('telegram_prefs') or {}).get('health') is False:return False
        import telegram_config
        from desk_identity import tag_message
        creds=telegram_config.active()
        if not creds:return False
        (send or telegram_config.send)(*creds,tag_message(text));return True
    except Exception:return False

POLL=5   # seconds; the stale alert needs 90 s of silence, so 5 s is plenty and keeps the bot's database quieter
KEYS=('health_session','health_shutdown','running','heartbeat','telegram_prefs')   # only what inspect()/notify() read

def run(db_path,pid,session,timeout,send=None):
    root=Path(db_path).parent;last=None;meta={}
    # only the desk's own database (beside .env) may alert: a test copy in a temp folder never messages the phone
    alerts=send is not None or root.resolve()==Path(__file__).resolve().parent
    while True:
        now=time.time()
        try:
            with sqlite3.connect(db_path,timeout=2) as db:
                meta={k:json.loads(v) for k,v in db.execute('SELECT key,value FROM meta WHERE key IN (%s)'%','.join('?'*len(KEYS)),KEYS)}
            status=inspect(meta,alive(pid),session,timeout,now)
        except Exception:status='BOT EXITED' if alive(pid) is False else 'DATABASE UNAVAILABLE'
        if status=='SUPERSEDED':return
        text=alert_text(status,last,timeout)
        if text and alerts:notify(meta,text,send)
        report=dict(status=status,updated_epoch=now,session=session,parent_pid=pid,local_only=True)
        temporary=root/'health_watchdog.json.tmp';temporary.write_text(json.dumps(report));temporary.replace(root/'health_watchdog.json')
        if status!=last and status not in ('WATCHING','STOPPED'):
            with (root/'health_alerts.jsonl').open('a') as stream:stream.write(json.dumps(report)+'\n')
        try:
            with sqlite3.connect(db_path,timeout=2) as db:
                db.execute('PRAGMA synchronous=NORMAL')  # do not force a disk flush every few seconds
                current=db.execute("SELECT value FROM meta WHERE key='health_session'").fetchone()
                if current and json.loads(current[0])==session:db.execute("INSERT OR REPLACE INTO meta VALUES ('health_watchdog',?)",(json.dumps(report),))
        except Exception:pass
        if status in ('STOPPED','BOT EXITED','BOT ERROR'):return
        last=status;time.sleep(POLL)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--db',required=True);p.add_argument('--pid',required=True,type=int);p.add_argument('--session',required=True);p.add_argument('--timeout',type=float,default=90)
    a=p.parse_args();run(a.db,a.pid,a.session,max(10,a.timeout))
