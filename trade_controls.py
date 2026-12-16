"""Validated controls and broker-currency risk calculations."""
import datetime
import math
import re
from decimal import Decimal, ROUND_FLOOR
DEFAULTS=dict(pair_lots={},risk_enabled=True,risk_percent=.5,partial_enabled=False,partial_percent=50.,breakeven_enabled=False,breakeven_offset_points=0.,trailing_enabled=False,trailing_start_r=1.,trailing_distance_r=1.,max_positions=6,trade_windows={},daily_target=0.,daily_loss=0.,daily_target_step=0.,daily_target_steps=0,daily_target_breakeven=True)

# Per-strategy trade-time windows are expressed in MT5 server time (the broker wall clock),
# to match how the dashboard report shows timestamps. A window only gates NEW entries.
WINDOW_STRATEGIES={'BBMA','CONFLUENCE','ORB'}

def _hhmm(value):
    m=re.fullmatch(r'([01]\d|2[0-3]):([0-5]\d)',str(value))
    if not m:raise ValueError('Trade-window time must be HH:MM (24h)')
    return int(m.group(1))*60+int(m.group(2))

def _fmt_min(total):
    return f'{total//60:02d}:{total%60:02d}'

def validate_windows(windows):
    if not isinstance(windows,dict) or len(windows)>len(WINDOW_STRATEGIES):raise ValueError('Invalid trade windows')
    clean={}
    for strategy,win in windows.items():
        if strategy not in WINDOW_STRATEGIES:raise ValueError('Unknown strategy for trade window: '+str(strategy))
        if not isinstance(win,dict) or set(win)-{'enabled','start','end'}:raise ValueError('Invalid trade window')
        start,end=_hhmm(win.get('start','00:00')),_hhmm(win.get('end','00:00'))
        clean[strategy]={'enabled':bool(win.get('enabled',False)),'start':_fmt_min(start),'end':_fmt_min(end)}
    return clean

def in_trade_window(windows,strategy,minute_of_day):
    """True when the strategy may open a NEW entry at this MT5-server minute-of-day.
    No window, a disabled window, or start==end (treated as all day) never blocks."""
    win=(windows or {}).get(strategy)
    if not win or not win.get('enabled'):return True
    start,end=_hhmm(win['start']),_hhmm(win['end'])
    if start==end:return True
    if start<end:return start<=minute_of_day<end
    return minute_of_day>=start or minute_of_day<end  # window wraps past midnight

def validate_pair_hours(hours):
    """Per-pair entry hours {symbol: {'start','end'}} (HH:MM, MT5 server time; start != end). A pair listed
    here uses these hours INSTEAD of its strategy's trade window (Confluence pairs, Settings popup)."""
    if not isinstance(hours,dict) or len(hours)>60:raise ValueError('Invalid pair hours')
    clean={}
    for sym,win in hours.items():
        if not isinstance(sym,str) or not re.fullmatch(r'[A-Za-z0-9._#+-]{1,32}',sym):raise ValueError('Invalid pair for hours')
        if not isinstance(win,dict) or set(win)-{'start','end'}:raise ValueError('Pair hours need start and end')
        start,end=_hhmm(win.get('start')),_hhmm(win.get('end'))
        if start==end:raise ValueError(f'{sym}: From and To hours must differ')
        clean[sym]={'start':_fmt_min(start),'end':_fmt_min(end)}
    return dict(sorted(clean.items()))

def entry_window(windows,strategy,symbol,pair_hours=None):
    """The window that gates a NEW entry: the pair's own hours when set, else the strategy's window."""
    own=(pair_hours or {}).get(symbol)
    return dict(own,enabled=True) if own else (windows or {}).get(strategy)

def server_minute(utc_epoch,offset_hours):
    """Minute-of-day on the broker wall clock for a UTC epoch (offset_hours = broker ahead of UTC)."""
    server=datetime.datetime.utcfromtimestamp(utc_epoch+float(offset_hours)*3600)
    return server.hour*60+server.minute

def validate(values):
    if not isinstance(values,dict) or set(values)-set(DEFAULTS):raise ValueError('Unknown trade control')
    d={**DEFAULTS,**values}
    d['trade_windows']=validate_windows(d.get('trade_windows') or {})
    for k in ('risk_enabled','partial_enabled','breakeven_enabled','trailing_enabled','daily_target_breakeven'):
        if not isinstance(d[k],bool):raise ValueError(k+' must be boolean')
    for k,lo,hi in [('risk_percent',.01,2),('partial_percent',1,99),('breakeven_offset_points',0,1000),('trailing_start_r',.1,10),('trailing_distance_r',.1,10)]:
        v=d[k]
        if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not lo<=v<=hi:raise ValueError(k+' outside permitted range')
    cap=d['max_positions']
    if isinstance(cap,float) and cap.is_integer():cap=int(cap)
    if isinstance(cap,bool) or not isinstance(cap,int) or not 1<=cap<=30:raise ValueError('max_positions must be a whole number from 1 to 30')
    d['max_positions']=cap
    goal=d['daily_target']   # daily profit target in the account currency (daily_target.py); 0 = off
    if isinstance(goal,bool) or not isinstance(goal,(int,float)) or not math.isfinite(goal) or not 0<=goal<=10_000_000:raise ValueError('daily_target must be 0 (off) or a positive amount')
    d['daily_target']=float(goal)
    for k in ('daily_target','daily_loss','daily_target_step'):   # daily_loss: loss limit; daily_target_step: auto increase; 0 = off
        v=d[k]
        if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not 0<=v<=10_000_000:raise ValueError(f'{k} must be 0 (off) or a positive amount')
        d[k]=float(v)
    n=d['daily_target_steps']   # how many times the target is raised by daily_target_step in one day
    if isinstance(n,float) and n.is_integer():n=int(n)
    if isinstance(n,bool) or not isinstance(n,int) or not 0<=n<=100:raise ValueError('daily_target_steps must be a whole number from 0 to 100')
    d['daily_target_steps']=n
    lots=d['pair_lots']
    if not isinstance(lots,dict) or len(lots)>50:raise ValueError('Invalid pair lot map')
    clean={}
    for symbol,volume in lots.items():
        if not isinstance(symbol,str) or not re.fullmatch(r'[A-Za-z0-9_.#-]{1,64}',symbol):raise ValueError('Invalid exact broker symbol')
        if isinstance(volume,bool) or not isinstance(volume,(int,float)) or not math.isfinite(volume) or not 0<volume<=100:raise ValueError('Pair lot must be positive, finite and <=100')
        clean[symbol]=float(volume)
    d['pair_lots']=clean
    return d

# Fixed lot per strategy and pair (Settings → strategy popup → Pairs & lot), stored in its own meta key so
# the Account & risk save (which replaces 'trade_controls') never touches it. Keys: the live strategies and
# Live Test agents trading live (their ledger name AGENT:<8 hex>). A strategy lot wins over the shared
# pair lot; neither set = risk-based sizing (or the configured fixed lot when risk sizing is off).
STRATEGY_LOTS_KEY='strategy_lots'
_LOT_OWNER=re.compile(r'(BBMA|CONFLUENCE|ORB|AGENT:[0-9a-f]{8})')

def _clean_lots(lots):
    if not isinstance(lots,dict) or len(lots)>50:raise ValueError('Invalid pair lot map')
    clean={}
    for symbol,volume in lots.items():
        if not isinstance(symbol,str) or not re.fullmatch(r'[A-Za-z0-9_.#-]{1,64}',symbol):raise ValueError('Invalid exact broker symbol')
        if isinstance(volume,bool) or not isinstance(volume,(int,float)) or not math.isfinite(volume) or not 0<volume<=100:raise ValueError('Pair lot must be positive, finite and <=100')
        clean[symbol]=float(volume)
    return clean

def validate_strategy_lots(value):
    if not isinstance(value,dict) or len(value)>60:raise ValueError('Invalid strategy lot map')
    out={}
    for owner,lots in value.items():
        if not isinstance(owner,str) or not _LOT_OWNER.fullmatch(owner):raise ValueError('Unknown strategy for lot')
        clean=_clean_lots(lots)
        if clean:out[owner]=clean
    return out

def load_strategy_lots(store):
    import json
    if store is None:return {}
    try:
        with store.connect() as db:
            r=db.execute('SELECT value FROM meta WHERE key=?',(STRATEGY_LOTS_KEY,)).fetchone()
        return validate_strategy_lots(json.loads(r['value'])) if r else {}
    except Exception:
        return {}

def save_strategy_lots(store,owner,lots):
    """Replace ONE strategy's (or agent's) lot map; an empty map removes it. Returns the whole map."""
    import json
    if not isinstance(owner,str) or not _LOT_OWNER.fullmatch(owner):raise ValueError('Unknown strategy for lot')
    clean=_clean_lots(lots)
    current=load_strategy_lots(store)
    if clean:current[owner]=clean
    else:current.pop(owner,None)
    current=validate_strategy_lots(current)
    with store.connect() as db:
        db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)',(STRATEGY_LOTS_KEY,json.dumps(current)))
    return current

def entry_sizing(settings,symbol,fallback=.01,strategy=None):
    """Fixed lot for this exact broker symbol: the strategy's own lot first, then the shared pair lot
    (no suffix guessing). A fixed lot switches risk sizing off for that entry."""
    fixed=((settings.get('strategy_lots') or {}).get(strategy) or {}).get(symbol) if strategy else None
    if fixed is None:fixed=settings.get('pair_lots',{}).get(symbol)
    return ({**settings,'risk_enabled':False},fixed) if fixed is not None else (settings,fallback)

def controls(store,cfg):
    import json
    d={**DEFAULTS,**cfg.get('trade_controls',{})}
    # Older configurations retain fixed-lot execution until explicitly upgraded.
    if 'trade_controls' not in cfg:d['risk_enabled']=False
    # Until saved in the dashboard, the cap comes from config.json (real_execution / demo_execution max_positions).
    d['max_positions']=int((cfg.get('real_execution') or cfg.get('demo_execution') or {}).get('max_positions',d['max_positions']))
    with store.connect() as db:
        r=db.execute("SELECT value FROM meta WHERE key='trade_controls'").fetchone()
    out=validate({**d,**(json.loads(r['value']) if r else {})})
    out['strategy_lots']=load_strategy_lots(store)
    return out

def floor_volume(value,step):
    return float((Decimal(str(value))/Decimal(str(step))).to_integral_value(rounding=ROUND_FLOOR)*Decimal(str(step)))

def estimate(mt5,symbol,side,entry,sl,tp1,tp2,settings,fixed_lot=.01,strategy=None):
    settings,fixed_lot=entry_sizing(settings,symbol,fixed_lot,strategy)
    a=mt5.account_info();info=mt5.symbol_info(symbol)
    if a is None or info is None:raise ValueError('Risk sizing: account/symbol unavailable')
    equity=float(a.equity)
    if not math.isfinite(equity) or equity<=0:raise ValueError('Risk sizing requires positive equity')
    action=mt5.ORDER_TYPE_BUY if side=='BUY' else mt5.ORDER_TYPE_SELL
    minimum,maximum,step=map(float,(info.volume_min,info.volume_max,info.volume_step))
    if not (step>0 and minimum>0 and maximum>=minimum):raise ValueError('Invalid broker volume limits')
    def pnl(volume,price):
        p=mt5.order_calc_profit(action,symbol,volume,entry,price)
        if p is None or not math.isfinite(float(p)):raise ValueError('Broker profit calculation unavailable')
        return float(p)
    unit=pnl(minimum,sl)
    if unit>=0:raise ValueError('SL must imply a loss')
    budget=equity*settings['risk_percent']/100
    volume=floor_volume(min(maximum,budget/(-unit/minimum)),step) if settings['risk_enabled'] else fixed_lot
    if volume<minimum or volume>maximum or abs(volume/step-round(volume/step))>1e-6:raise ValueError('Risk lot below minimum or off volume grid; no upward rounding')
    loss=-pnl(volume,sl);gain1=pnl(volume,tp1);gain2=pnl(volume,tp2)
    if gain1<=0 or gain2<=0:raise ValueError('TP must imply a profit')
    if settings['risk_enabled'] and loss>budget+1e-7:raise ValueError('Rounded volume exceeds risk budget')
    return dict(volume=volume,equity=equity,risk_percent=settings['risk_percent'] if settings['risk_enabled'] else loss/equity*100,budget=budget if settings['risk_enabled'] else loss,estimated_loss=loss,estimated_tp1=gain1,estimated_tp2=gain2,rr1=gain1/loss,rr2=gain2/loss,currency=a.currency,basis='Broker order_calc_profit; before commission, swap, gaps and slippage. Full-volume TP estimates; partial/SL management changes outcomes.')
