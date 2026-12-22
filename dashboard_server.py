"""Loopback-only BBMA dashboard with validated same-origin control settings. Standard-library HTTP server."""
from __future__ import annotations
import argparse
import csv
import gzip
import io
import json
import re
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import time
from urllib.parse import urlsplit, parse_qs
from dashboard_store import Store

ROOT=Path(__file__).resolve().parent


# Heavy per-trade context (entry-time candle captures) is only needed in the trade-detail dialog,
# which loads it from /api/trade. The 5-second /api/status poll omits it.
HEAVY_TRADE_CONTEXT=('chart','review')


def pair_activity(charts):
    """Last two H1 ranges vs the usual H1 range (the page's 'most active pair' pick), or None."""
    b=[v for v in (charts or {}).get('H1') or [] if isinstance(v,dict) and isinstance(v.get('high'),(int,float)) and isinstance(v.get('low'),(int,float))]
    if len(b)<20:return None
    rng=lambda v:v['high']-v['low']
    base=sum(rng(v) for v in b[:-2])/(len(b)-2)
    return (rng(b[-1])+rng(b[-2]))/2/base if base>0 else None


def light_snapshot(snap,chart_pair=None):
    """chart_pair: the page asks for candles of the pair on screen only (others get just their activity ratio);
    None = an older page, which gets every chart."""
    for o in snap.get('demo_orders') or []:
        ctx=o.get('context')
        if isinstance(ctx,dict) and any(k in ctx for k in HEAVY_TRADE_CONTEXT):
            o['context']={k:v for k,v in ctx.items() if k not in HEAVY_TRADE_CONTEXT}
            o['context_trimmed']=True
    for x in snap.get('symbols') or []:
        if isinstance(x.get('charts'),dict) and x['charts']:x.pop('chart',None)  # multi-timeframe charts supersede the single chart
        x.pop('review_market',None)  # research capture for Trade Review; never read by the page
        if chart_pair is not None and x.get('symbol')!=chart_pair:
            x['activity']=pair_activity(x.get('charts'));x.pop('charts',None);x.pop('chart',None);x['charts_omitted']=True
    try:
        from telegram_notify import status_view
        snap.setdefault('meta',{})['telegram']=status_view()  # on/off + configured only; never the token
    except Exception:pass
    try:
        from desk_identity import desk_name
        snap.setdefault('meta',{})['desk_name']=desk_name(snap.get('meta'))  # which desk (several on one PC)
    except Exception:pass
    return snap


def remote_hosts(cfg):
    """Tailscale names (<pc>.<tailnet>.ts.net) that may VIEW the dashboard through `tailscale serve`.
    Only *.ts.net names are accepted; controls (POST) stay limited to this PC either way."""
    out=[]
    for h in (cfg or {}).get('dashboard_remote_hosts') or []:
        h=str(h).strip().lower().rstrip('.')
        if re.fullmatch(r'[a-z0-9-]+(\.[a-z0-9-]+)*\.ts\.net',h):out.append(h)
        else:print(f'Dashboard: ignoring dashboard_remote_hosts entry {h!r} (only Tailscale *.ts.net names are allowed)',flush=True)
    return tuple(out)


def build_server(store, port=8765, remote=(), access=None):
    view_hosts=('127.0.0.1','localhost')+tuple(remote)
    fixed=access is not None      # tests pass it; otherwise Admin PC or a licensed User (licence.py)
    held={'access':access,'at':0.0}
    def acc():
        # a User's licence can change while the dashboard runs (Admin's update fetched by the launcher)
        if not fixed and time.time()-held['at']>60:
            import licence
            held['access']=licence.access();held['at']=time.time()
        return held['access']
    from dashboard_access import get_allowed,post_allowed,user_controls,public_view,is_admin,follows_admin,CHOICES_KEY
    def user_choices(update):
        """Remember a User's own strategy choices so applying the licence again keeps them."""
        with store.connect() as db:
            row=db.execute('SELECT value FROM meta WHERE key=?',(CHOICES_KEY,)).fetchone()
            cur=json.loads(row['value']) if row else {}
            if 'disabled_pairs' in update:cur['disabled_pairs']={**(cur.get('disabled_pairs') or {}),**update.pop('disabled_pairs')}
            cur.update(update)
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)',(CHOICES_KEY,json.dumps(cur)))
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass

        def send(self, body, mime, code=200, attachment=None):
            zipped=len(body)>512 and 'gzip' in self.headers.get('Accept-Encoding','') and mime.split(';')[0] in ('application/json','text/html','text/css','application/javascript','text/javascript')
            if zipped:body=gzip.compress(body,5)   # /api/status is ~2-3 MB of JSON every 5 s; gzip cuts it ~10x
            self.send_response(code)
            self.send_header('Content-Type',mime)
            if zipped:self.send_header('Content-Encoding','gzip')
            self.send_header('Vary','Accept-Encoding')
            self.send_header('Content-Length',str(len(body)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Referrer-Policy','no-referrer')
            self.send_header('X-Frame-Options','DENY')
            self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'")
            if attachment:
                self.send_header('Content-Disposition',f'attachment; filename="{attachment}"')
            self.end_headers();self.wfile.write(body)

        def do_POST(self):
            origin=self.headers.get('Origin','')
            host=self.headers.get('Host','')
            if host not in (f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}') or origin!='http://'+host or self.headers.get('X-Dashboard-Request')!='controls' or self.headers.get('Content-Type')!='application/json':
                return self.send(b'Forbidden','text/plain',403)
            if self.path not in ('/api/controls','/api/pair-controls','/api/bbma-tp-mode','/api/early-exit','/api/portfolio-controls','/api/replay-settings','/api/replay-version','/api/strategy-settings','/api/duplicate-ack','/api/telegram-prefs','/api/telegram-test','/api/backup-now','/api/live-test-control','/api/quant-run','/api/agent-execution','/api/agent-management','/api/strategy-lots','/api/users-issue','/api/record-gate'):return self.send(b'Not found','text/plain',404)
            if not post_allowed(acc(),self.path):return self.send(b'Admin only: this change is not available on a User licence','text/plain',403)
            if self.path in ('/api/strategy-settings','/api/pair-controls') and follows_admin(acc()):
                return self.send(b"Your licence follows Admin's settings: only lots and risk sizing can change",'text/plain',403)
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=4096:raise ValueError('Invalid length')
                if self.path in ('/api/replay-settings','/api/replay-version'):
                    from replay_lab import initialise,register_settings,add_version
                    initialise(store)
                    values=json.loads(self.rfile.read(size))
                    with store.connect() as db:
                        if self.path=='/api/replay-settings':key=register_settings(db,values)
                        else:
                            if not isinstance(values,dict) or set(values)!=set(('name','policy')):raise ValueError('Invalid version request')
                            if db.execute('SELECT count(*) FROM strategy_versions').fetchone()[0]>=30:raise ValueError('Version limit reached')
                            key=add_version(db,values['name'],values['policy'])
                    return self.send(json.dumps({'ok':True,'id':key,'research_only':True}).encode(),'application/json')
                if self.path in ('/api/trading-switch','/api/close-all'):   # this account (Overview)
                    import trading_switch
                    body=json.loads(self.rfile.read(size))
                    if not isinstance(body,dict):raise ValueError('Invalid request')
                    if self.path=='/api/close-all':out=trading_switch.request_close(store)
                    else:
                        if not isinstance(body.get('off'),bool):raise ValueError('Expected off: true/false')
                        try:out=trading_switch.set_off(store,body['off'])
                        except PermissionError as exc:return self.send(str(exc).encode(),'text/plain',403)
                    return self.send(json.dumps({'ok':True,'state':out}).encode(),'application/json')
                if self.path=='/api/user-trading':   # Admin: a User's trading on/off or Close all, through their licence
                    import licence,licence_follow,trading_switch
                    body=json.loads(self.rfile.read(size))
                    if not isinstance(body,dict) or str(body.get('acct')) not in licence.issued():raise ValueError('Unknown user')
                    if 'off' in body and not isinstance(body['off'],bool):raise ValueError('Expected off: true/false')
                    entry=trading_switch.set_user(store,body['acct'],off=body.get('off'),close_all=body.get('close_all') is True)
                    try:cfg=json.loads((ROOT/'config.json').read_text(encoding='utf-8-sig'))
                    except Exception:cfg={}
                    done=licence_follow.refresh(licence_follow.desired(store,cfg),only=body['acct'])
                    x=licence.issued().get(str(body['acct']),{})
                    return self.send(json.dumps({'ok':True,'entry':entry,'published':bool(done) and bool(x.get('published')),
                                                 'message':x.get('publish_message') if done else 'Licence not re-saved (expired?)'}).encode(),'application/json')
                if self.path=='/api/users-issue':
                    import licence,agent_management
                    body=json.loads(self.rfile.read(size))
                    if not isinstance(body,dict):raise ValueError('Invalid user')
                    agents=list(body.get('agents') or [])
                    rules={a:r for a,r in agent_management.load_overrides(store).items() if a in agents}   # Admin's exit rules go with each agent
                    if body.get('follow_admin',True) is not False:   # follows Admin: the whole desk, kept in step by licence_follow
                        import licence_follow
                        try:cfg=json.loads((ROOT/'config.json').read_text(encoding='utf-8-sig'))
                        except Exception:cfg={}
                        want=licence_follow.desired(store,cfg);agents,rules=want['agents'],want['agent_rules'];body['strategies']=want['strategies']
                    import licence_apply,trading_switch
                    try:cfg=json.loads((ROOT/'config.json').read_text(encoding='utf-8-sig'))
                    except Exception:cfg={}
                    # create = new user (new password, new file to hand over) · save = same password and end date ·
                    # renew = same password, end date + days · reset = new temporary password. All but create keep
                    # the sync key, so the User's launcher fetches the change from GitHub (licence_sync.py).
                    mode=body.get('mode','create')
                    if mode not in ('create','save','renew','reset'):raise ValueError('Invalid mode')
                    try:
                        days=int(body.get('days',licence.DEFAULT_DAYS));old=licence.current(body.get('acct')) if mode!='create' else None
                        if mode!='create' and old is None:raise licence.LicenceError('No licence issued to this account yet: use Create licence')
                        expires=None
                        if mode=='save':
                            expires=old['expires']
                            if expires<=time.time():raise licence.LicenceError('This licence has expired: use Renew')
                        elif mode=='renew':expires=min(max(time.time(),old['expires'])+days*86400,time.time()+366*86400)
                        lic=licence.issue(body.get('acct'),body.get('name'),body.get('password') if mode in ('create','reset') else None,
                                          tabs=body.get('tabs'),agents=agents,agent_rules=rules,days=days,expires=expires,keep=mode!='create',
                                          strategies=body.get('strategies') or [],desk=dict(licence_apply.snapshot(store,cfg),follow_admin=body.get('follow_admin',True) is not False,
                                                                             **trading_switch.desk_fields(trading_switch.users(store).get(str(body.get('acct'))))))
                    except licence.LicenceError as exc:return self.send(str(exc).encode(),'text/plain',400)
                    import licence_sync
                    pub=licence_sync.publish(ROOT,lic)
                    licence.mark_published(lic['acct'],pub)
                    return self.send(json.dumps({'ok':True,'mode':mode,'acct':lic['acct'],'expires':lic['expires'],'published':pub,
                                                 'file':f"grympha_licence_{lic['acct']}.json"}).encode(),'application/json')
                if self.path=='/api/backup-now':
                    import db_backup
                    self.rfile.read(size)
                    try:cfg=json.loads((ROOT/'config.json').read_text(encoding='utf-8-sig'))
                    except Exception:cfg={}
                    started=db_backup.start(store,ROOT,cfg,force=True)
                    return self.send(json.dumps({'ok':True,'started':started}).encode(),'application/json')
                if self.path=='/api/telegram-prefs':
                    from telegram_notify import save_prefs
                    return self.send(json.dumps({'ok':True,'prefs':save_prefs(store,json.loads(self.rfile.read(size)))}).encode(),'application/json')
                if self.path=='/api/telegram-test':
                    import telegram_config
                    self.rfile.read(size)
                    creds=telegram_config.active()
                    if not creds:return self.send(b'Telegram is off or not set up. Use the launcher: Telegram alerts row.','text/plain',409)
                    from desk_identity import tag_message
                    try:telegram_config.send(*creds,tag_message('\u2705 Grympha Trading Desk: test message from the dashboard. No trade was placed.'))
                    except RuntimeError as exc:return self.send(str(exc).encode(),'text/plain',502)
                    return self.send(b'{"ok":true}','application/json')
                if self.path=='/api/duplicate-ack':
                    from duplicate_guard import acknowledge
                    body=json.loads(self.rfile.read(size))
                    if not isinstance(body,dict) or set(body)!={'tickets'}:raise ValueError('Expected tickets')
                    return self.send(json.dumps({'ok':True,'acknowledged':acknowledge(store,body['tickets'])}).encode(),'application/json')
                if self.path=='/api/strategy-settings':
                    from strategy_settings import save as save_strategy
                    body=json.loads(self.rfile.read(size))
                    if not is_admin(acc()):        # a User: Confluence score / own hours per pair only
                        import strategy_settings,dashboard_access as da
                        try:cfg=json.loads((ROOT/'config.json').read_text(encoding='utf-8-sig'))
                        except Exception:cfg={}
                        body,mine=da.user_strategy_settings(strategy_settings.load(store,cfg),body,acc().get('strategies'))
                        saved=save_strategy(store,body)
                        user_choices(mine)
                        return self.send(json.dumps({'ok':True,'settings':saved}).encode(),'application/json')
                    saved=save_strategy(store,body)
                    return self.send(json.dumps({'ok':True,'settings':saved}).encode(),'application/json')
                if self.path=='/api/record-gate':
                    import record_gate,record_gate_runner
                    body=json.loads(self.rfile.read(size))
                    if not isinstance(body,dict):raise ValueError('Invalid validator request')
                    act=body.get('action')
                    try:
                        if act in ('approve','reject'):record_gate.decide(store,str(body.get('slot_key') or ''),act=='approve',time.time())
                        elif act in ('block','unblock','auto'):record_gate.manual(store,str(body.get('slot_key') or ''),act,time.time())
                        elif act=='mode':record_gate.set_mode(store,body.get('value'))
                        elif act=='recheck':record_gate_runner.start(store,monthly=False)
                        else:raise ValueError('Unknown action')
                    except RuntimeError as exc:return self.send(str(exc).encode(),'text/plain',409)
                    except ValueError as exc:return self.send(str(exc).encode(),'text/plain',400)
                    return self.send(json.dumps({'ok':True,'validator':record_gate.panel(store,record_gate_runner.status(store))},allow_nan=False).encode(),'application/json')
                if self.path=='/api/quant-run':
                    import quant_runner
                    body=json.loads(self.rfile.read(size))
                    if not isinstance(body,dict):raise ValueError('Invalid backtest request')
                    try:
                        if body.get('action')=='stop':job=quant_runner.stop(store)
                        elif body.get('action')=='start':
                            days=body.get('days')
                            if not isinstance(days,int) or isinstance(days,bool):raise ValueError('Invalid days')
                            variant=body.get('variant')
                            if variant is not None and (not isinstance(variant,str) or len(variant)>160):raise ValueError('Invalid variant')
                            job=quant_runner.start(store,str(body.get('strategy') or ''),str(body.get('symbol') or 'ALL'),days,variant=variant)
                        else:raise ValueError('Unknown action')
                    except RuntimeError as exc:return self.send(str(exc).encode(),'text/plain',409)
                    return self.send(json.dumps({'ok':True,'job':job}).encode(),'application/json')
                if self.path=='/api/strategy-lots':
                    from trade_controls import save_strategy_lots
                    body=json.loads(self.rfile.read(size))
                    if not isinstance(body,dict) or set(body)!={'strategy','lots'}:raise ValueError('Expected strategy and lots')
                    if not is_admin(acc()):        # a User: lots of their licensed strategies and agents only
                        import agent_execution
                        mine=set(acc().get('strategies') or [])|{a.get('ledger') for a in agent_execution.load(store).values()}
                        if body['strategy'] not in mine:return self.send(b'Not one of your licensed strategies or agents','text/plain',403)
                    saved=save_strategy_lots(store,body['strategy'],body['lots'])
                    return self.send(json.dumps({'ok':True,'strategy_lots':saved}).encode(),'application/json')
                if self.path=='/api/agent-execution':
                    import agent_execution
                    body=json.loads(self.rfile.read(size))
                    if not isinstance(body,dict) or set(body)!={'agent_id','on'}:raise ValueError('Expected agent_id and on')
                    agent_execution.set_enabled(store,body['agent_id'],body['on'])
                    return self.send(json.dumps({'ok':True,'agents':agent_execution.view(store)}).encode(),'application/json')
                if self.path=='/api/agent-management':
                    from agent_management import save_override
                    body=json.loads(self.rfile.read(size))
                    if not isinstance(body,dict) or set(body)!={'agent_id','management'}:raise ValueError('Expected agent_id and management')
                    with store.connect() as db:
                        row=db.execute('SELECT config FROM live_test_agents WHERE id=?',(body['agent_id'],)).fetchone()
                    import live_test_variant
                    if row and live_test_variant.is_variant(json.loads(row['config'] or '{}')):
                        return self.send(b"A variant's rules are fixed: make a new variant instead",'text/plain',400)
                    saved=save_override(store,body['agent_id'],body['management'])
                    return self.send(json.dumps({'ok':True,'agent_management':saved}).encode(),'application/json')
                if self.path=='/api/live-test-control':
                    from live_test import LiveTestEngine, build_agent
                    body=json.loads(self.rfile.read(size))
                    if not isinstance(body,dict):raise ValueError('Invalid Live Test control')
                    eng=LiveTestEngine(store);action=body.get('action')
                    if action in ('start','pause'):
                        if body.get('agent_id') not in eng.agents:raise ValueError('Unknown agent')
                        from live_test import current_live_versions,is_superseded
                        if action=='start' and is_superseded(eng.agents[body['agent_id']].agent.strategy_id,body['agent_id'],current_live_versions(store)):
                            return self.send(b'Old version: replaced by the version on the current settings (already in the list). Its trades are kept; it cannot be started.','text/plain',409)
                        eng.set_status(body['agent_id'],'RUNNING' if action=='start' else 'PAUSED')
                    elif action=='register':
                        agent=build_agent(body.get('strategy_id'),body.get('config') or {})
                        if agent is None:raise ValueError('Unknown or unavailable strategy')
                        eng.register(agent,str(body.get('symbol') or 'XAUUSD'),'PAUSED')
                    elif action=='variant':        # a new paper agent: the base agent + fixed exit/stop/hours rules
                        import live_test_variant as lv
                        base=eng.agents.get(body.get('agent_id'))
                        if not base:return self.send(b'Unknown agent','text/plain',400)
                        if base.agent.strategy_id.startswith('LIVE_'):
                            return self.send(b'Live-strategy agents follow the dashboard settings: no variants','text/plain',400)
                        try:rules=lv.normalise(body.get('variant'))
                        except ValueError as exc:return self.send(str(exc).encode(),'text/plain',400)
                        agent=build_agent(base.agent.strategy_id,lv.make_config(base.agent.config,rules))
                        if agent is None:return self.send(b'Unknown or unavailable strategy','text/plain',400)
                        new_id=f'{agent.strategy_id}|{base.base_symbol}|{agent.config_id}'
                        with store.connect() as db:
                            if db.execute('SELECT 1 FROM live_test_agents WHERE id=?',(new_id,)).fetchone():
                                return self.send(b'This variant already exists','text/plain',409)
                            n=db.execute("SELECT COUNT(*) FROM live_test_agents WHERE config LIKE '%\"variant_rules\"%'").fetchone()[0]
                        if n>=100:return self.send(b'Variant limit reached (100)','text/plain',409)
                        la=eng.register(agent,base.base_symbol,'RUNNING')
                        return self.send(json.dumps({'ok':True,'agent_id':la.id,'label':agent.label()}).encode(),'application/json')
                    elif action in ('start_all','pause_all'):
                        want='RUNNING' if action=='start_all' else 'PAUSED'
                        only=body.get('strategy_id')
                        for aid,la in list(eng.agents.items()):
                            if only and la.agent.strategy_id!=only:continue
                            eng.set_status(aid,want)
                    else:raise ValueError('Unknown action')
                    return self.send(b'{"ok":true}','application/json')
                if self.path=='/api/bbma-tp-mode':
                    from structural_tp import save_mode
                    save_mode(store,json.loads(self.rfile.read(size)))
                    return self.send(b'{"ok":true}','application/json')
                if self.path=='/api/early-exit':
                    from trade_monitor import set_auto
                    set_auto(store,json.loads(self.rfile.read(size)))
                    return self.send(b'{"ok":true}','application/json')
                if self.path=='/api/pair-controls':
                    from pair_controls import save,disabled_pairs
                    body=json.loads(self.rfile.read(size))
                    if not is_admin(acc()):        # a User: pairs of their licensed strategies only
                        import dashboard_access as da
                        with store.connect() as db:
                            row=db.execute("SELECT value FROM meta WHERE key='strategies'").fetchone()
                        body,mine=da.user_pairs(disabled_pairs(store),body,acc().get('strategies'),json.loads(row['value']) if row else {})
                        save(store,body)
                        user_choices({'disabled_pairs':mine})
                        return self.send(b'{"ok":true}','application/json')
                    save(store,body)
                    return self.send(b'{"ok":true}','application/json')
                if self.path=='/api/portfolio-controls':
                    from portfolio_guard import save_settings
                    values=save_settings(store,json.loads(self.rfile.read(size)))
                    return self.send(json.dumps({'ok':True,'controls':values}).encode(),'application/json')
                from trade_controls import validate
                body=json.loads(self.rfile.read(size))
                if not is_admin(acc()):       # a User changes only lots, risk, position cap and trading hours
                    from trade_controls import controls as current_controls
                    try:cfg=json.loads((ROOT/'config.json').read_text(encoding='utf-8-sig'))
                    except Exception:cfg={}
                    saved={k:v for k,v in current_controls(store,cfg).items() if k!='strategy_lots'}
                    body=user_controls(saved,body if isinstance(body,dict) else {},follows_admin(acc()))
                values=validate(body)
                with store.connect() as db:db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)',('trade_controls',json.dumps(values)))
                return self.send(json.dumps({'ok':True,'controls':values}).encode(),'application/json')
            except (ValueError,TypeError):return self.send(b'Invalid controls','text/plain',400)

        def do_GET(self):
            host=self.headers.get('Host','').split(':')[0].lower()
            if host not in view_hosts:                 # remote Tailscale names: read-only (do_POST is PC-only)
                return self.send(b'Invalid host','text/plain',403)
            path=urlsplit(self.path).path
            if not get_allowed(acc(),path):return self.send(b'Not available on this licence','text/plain',403)
            if path=='/api/users':
                import licence,agent_execution
                with store.connect() as db:
                    rows=db.execute("SELECT id,strategy_id,symbol,config,status FROM live_test_agents WHERE status!='REMOVED' AND strategy_id NOT IN ('LIVE_BBMA','LIVE_CONFLUENCE','LIVE_ORB')").fetchall()
                live=agent_execution.load(store)
                agents=[dict(id=r['id'],label=agent_execution._label(r['strategy_id'],r['config']),symbol=r['symbol'],status=r['status'],live=r['id'] in live) for r in rows if r['id'] in live and '"variant_rules"' not in (r['config'] or '')]   # a variant lives only in this database: no licence
                import licence_apply
                try:cfg=json.loads((ROOT/'config.json').read_text(encoding='utf-8-sig'))
                except Exception:cfg={}
                orb_trades=licence_apply.snapshot(store,cfg)['strategy_settings']['orb'].get('trade')
                body=dict(issued=licence.issued(),tabs=licence.TAB_NAMES,default_tabs=list(licence.DEFAULT_TABS),agents=agents,default_days=licence.DEFAULT_DAYS,
                          strategies=licence_apply.summary(store,cfg),orb_trades=bool(orb_trades),
                          reports=licence._read_json(licence.ROOT/'admin'/'reports.json',{}) or {},report_on=bool(licence.report_target()),
                          controls=__import__('trading_switch').users(store))
                return self.send(json.dumps(body,allow_nan=False).encode(),'application/json')
            if path=='/api/users-licence':
                import licence
                acct=parse_qs(urlsplit(self.path).query).get('acct',[''])[0]
                if not re.fullmatch(r'\d{1,12}',acct):return self.send(b'Invalid account','text/plain',400)
                f=licence.ROOT/'admin'/'licences'/f'grympha_licence_{acct}.json'
                if not f.is_file():return self.send(b'Licence not found','text/plain',404)
                return self.send(f.read_bytes(),'application/json',attachment=f.name)
            if path=='/api/replay':
                from replay_lab import summary
                query=parse_qs(urlsplit(self.path).query)
                try:report=summary(store,query.get('strategy',['ALL'])[0],query.get('symbol',['ALL'])[0])
                except ValueError:return self.send(b'Invalid research filters','text/plain',400)
                return self.send(json.dumps(report,allow_nan=False).encode(),'application/json')
            if path=='/api/platform':
                from platform_monitor import summary
                return self.send(json.dumps(summary(store),allow_nan=False).encode(),'application/json')
            if path=='/api/agent-execution':
                import agent_execution
                return self.send(json.dumps({'agents':agent_execution.view(store)},allow_nan=False).encode(),'application/json')
            if path=='/api/live-test':
                from live_test import LiveTestEngine
                import agent_execution
                query=parse_qs(urlsplit(self.path).query)
                try:since,until=(float(query[k][0]) if query.get(k) else None for k in ('from','to'))
                except ValueError:return self.send(b'Invalid date range','text/plain',400)
                report=LiveTestEngine(store).report(since=since,until=until)
                live=agent_execution.load(store)   # which agents also trade live (switched on by the user)
                for a in report.get('agents',[]):
                    a['trade_live']=a.get('id') in live
                    a['trade_live_allowed']=a.get('strategy_id') not in agent_execution.EXCLUDED
                return self.send(json.dumps(report,allow_nan=False).encode(),'application/json')
            if path=='/api/market-scout':
                from market_scout import report_view
                return self.send(json.dumps(report_view(store),allow_nan=False).encode(),'application/json')
            if path=='/api/quant-agent':
                from quant_agent import report_view as quant_view
                return self.send(json.dumps(quant_view(store),allow_nan=False).encode(),'application/json')
            if path=='/api/record-gate':
                import record_gate,record_gate_runner
                return self.send(json.dumps(record_gate.panel(store,record_gate_runner.status(store)),allow_nan=False).encode(),'application/json')
            if path=='/api/quant-run':
                import quant_runner
                body={'options':quant_runner.options(store),'days':list(quant_runner.DAY_CHOICES),'job':quant_runner.status(store)}
                return self.send(json.dumps(body,allow_nan=False).encode(),'application/json')
            if path=='/api/home':
                from home_view import build as home_build
                q=parse_qs(urlsplit(self.path).query)
                chart=dict(strategy=q.get('strategy',['BBMA'])[0][:200],pair=q.get('pair',['AUTO'])[0][:40])
                return self.send(json.dumps(home_build(store,chart=chart),allow_nan=False).encode(),'application/json')
            if path=='/api/bot-desk':
                import bot_desk
                try:off=json.loads((ROOT/'config.json').read_text(encoding='utf-8-sig')).get('tick_timestamp_offset_hours',0) or 0
                except Exception:off=0
                return self.send(json.dumps(bot_desk.build(store,mt5_offset=off),allow_nan=False).encode(),'application/json')
            if path=='/api/signal-agent':
                from signal_agent import report as signal_report
                return self.send(json.dumps(signal_report(store),allow_nan=False).encode(),'application/json')
            if path=='/api/settings-advice':
                from settings_advice import build as advice_build
                return self.send(json.dumps(advice_build(store),allow_nan=False).encode(),'application/json')
            if path=='/api/signal-calibration':
                from signal_calibration import report as calibration_report
                return self.send(json.dumps(calibration_report(store),allow_nan=False).encode(),'application/json')
            if path=='/api/live-test.csv':
                from live_test import LiveTestEngine
                agent=parse_qs(urlsplit(self.path).query).get('agent',[None])[0]
                eng=LiveTestEngine(store);rows=eng.csv_rows(agent)
                buf=io.StringIO(newline='');w=csv.DictWriter(buf,fieldnames=LiveTestEngine.CSV_FIELDS,extrasaction='ignore');w.writeheader()
                for r in rows:
                    w.writerow({k:("'"+str(r.get(k,'')) if str(r.get(k,'')).startswith(('=','+','-','@')) else r.get(k,'')) for k in LiveTestEngine.CSV_FIELDS})
                return self.send(buf.getvalue().encode('utf-8-sig'),'text/csv; charset=utf-8',attachment='live_test_trades.csv')
            if path=='/api/live-test-signals.csv':
                from live_test import LiveTestEngine
                agent=parse_qs(urlsplit(self.path).query).get('agent',[None])[0]
                eng=LiveTestEngine(store);rows=eng.signals_csv_rows(agent)
                buf=io.StringIO(newline='');w=csv.DictWriter(buf,fieldnames=LiveTestEngine.SIGNAL_CSV_FIELDS,extrasaction='ignore');w.writeheader()
                for r in rows:
                    w.writerow({k:("'"+str(r.get(k,'')) if str(r.get(k,'')).startswith(('=','+','-','@')) else r.get(k,'')) for k in LiveTestEngine.SIGNAL_CSV_FIELDS})
                return self.send(buf.getvalue().encode('utf-8-sig'),'text/csv; charset=utf-8',attachment='live_test_signals.csv')
            if path=='/api/ai-shadow':
                from ai_shadow import summary as shadow_summary
                return self.send(json.dumps(shadow_summary(store),allow_nan=False).encode(),'application/json')
            if path in ('/api/review','/api/performance.csv','/api/performance.pdf'):
                try:
                    from trade_review import summary
                    query=parse_qs(urlsplit(self.path).query)
                    filters=(query.get('strategy',['ALL'])[0],query.get('symbol',['ALL'])[0],
                             query.get('from',[None])[0],query.get('to',[None])[0])
                    exporting=path!='/api/review'
                    report=summary(store,*filters,all_reviews=exporting)
                    if not exporting:
                        return self.send(json.dumps(report,allow_nan=False).encode(),'application/json')
                    from performance_export import render
                    kind=path.rsplit('.',1)[1]
                    try:
                        body=render(report,filters,kind)
                    except ModuleNotFoundError as exc:
                        if exc.name!='reportlab':raise
                        return self.send(b'PDF export requires reportlab. Install requirements.txt and retry.','text/plain',503)
                    mime='application/pdf' if kind=='pdf' else 'text/csv; charset=utf-8'
                    return self.send(body,mime,attachment=f'grympha_performance_report.{kind}')
                except (ValueError,TypeError,OverflowError):return self.send(b'Invalid review filters','text/plain',400)
            if path=='/api/equity':
                try:
                    from equity_history import series
                    selected=parse_qs(urlsplit(self.path).query).get('range',['1W'])[0]
                    return self.send(json.dumps(series(store,selected),allow_nan=False).encode(),'application/json')
                except ValueError:return self.send(b'Invalid range; use 1D, 1W, 1M, 3M or ALL','text/plain',400)
            if path=='/api/daily':
                try:
                    selected=parse_qs(urlsplit(self.path).query).get('date',[None])[0]
                    return self.send(json.dumps(store.daily(selected),allow_nan=False).encode(),'application/json')
                except (ValueError,TypeError):return self.send(b'Invalid date; use YYYY-MM-DD through today','text/plain',400)
            if path=='/api/status':
                pair=parse_qs(urlsplit(self.path).query).get('chart')
                snap=light_snapshot(store.snapshot(),chart_pair=pair[0][:40] if pair else (None if 'chart=' not in self.path else ''))
                snap.setdefault('meta',{})['access']=public_view(acc())
                return self.send(json.dumps(snap,allow_nan=False).encode(),'application/json')
            if path=='/api/trade':
                key=parse_qs(urlsplit(self.path).query).get('key',[''])[0]
                row=next((o for o in store.snapshot().get('demo_orders',[]) if o.get('key')==key),None) if key else None
                if row is None:return self.send(b'Trade not found','text/plain',404)
                return self.send(json.dumps(row,allow_nan=False).encode(),'application/json')
            if path=='/api/export.csv':
                fields=['strategy','symbol','side','setup','entry','stop_loss','tp1','tp2','confirmation_utc','expires_utc','lifecycle','paper_price_pnl','paper_r','paper_decision','note']
                buf=io.StringIO(newline='');w=csv.DictWriter(buf,fieldnames=fields,extrasaction='ignore');w.writeheader()
                strategy=parse_qs(urlsplit(self.path).query).get('strategy',['ALL'])[0]
                for row in store.snapshot()['signals']:
                    if strategy!='ALL' and row['strategy']!=strategy: continue
                    tracking=row.get('tracking',{})
                    row=dict(row,paper_price_pnl=tracking.get('price_pnl'),paper_r=tracking.get('pnl_r'),paper_decision=tracking.get('decision'))
                    # Formula-neutralise textual CSV cells even if a custom symbol was supplied.
                    w.writerow({k:("'"+str(row.get(k,'')) if str(row.get(k,'')).startswith(('=','+','-','@')) else row.get(k,'')) for k in fields})
                return self.send(buf.getvalue().encode('utf-8-sig'),'text/csv; charset=utf-8',attachment="bbma_signals.csv")
            files={'/':'dashboard.html','/home':'home.html','/dashboard.css':'dashboard.css','/demo.json':'demo.json','/favicon.svg':'favicon.svg','/favicon.ico':'launcher_icon.ico'}
            # Dashboard scripts live in js/ (split by page area); only plain js/<name>.js files are served.
            if re.fullmatch(r'/js/[a-z][a-z0-9_-]*\.js',path):files[path]=path[1:]
            if path in files:
                p=ROOT/files[path]
                if p.is_file():
                    mime={'html':'text/html; charset=utf-8','js':'text/javascript; charset=utf-8','css':'text/css; charset=utf-8','json':'application/json','svg':'image/svg+xml','ico':'image/x-icon'}[p.suffix[1:]]
                    return self.send(p.read_bytes(),mime)
            return self.send(b'Not found','text/plain',404)
    return ThreadingHTTPServer(('127.0.0.1',port),Handler)


def start_dashboard(store,port=8765,remote=()):
    server=build_server(store,port,remote)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    return server


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--port',type=int,default=8765)
    p.add_argument('--config',default=str(ROOT/'config.json'))
    args=p.parse_args()
    try:cfg=json.loads(Path(args.config).read_text())
    except (OSError,ValueError):cfg={}
    server=build_server(Store(ROOT/'dashboard.sqlite3'),args.port,remote_hosts(cfg))
    print(f'Dashboard: http://127.0.0.1:{server.server_port} (keep the bot running separately)',flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()
