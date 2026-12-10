"""Dedicated Windows runtime supervisor; owns only its directly spawned children."""
import datetime as dt
from contextlib import closing
import json
import logging
from logging.handlers import RotatingFileHandler
import msvcrt
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT/'logs'
LOGS.mkdir(exist_ok=True)
logger = logging.getLogger('entti-supervisor')
logger.setLevel(logging.INFO)
logger.addHandler(RotatingFileHandler(LOGS/'supervisor.log',maxBytes=2_000_000,backupCount=5,encoding='utf-8'))

def healthy(url):
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url,timeout=4) as r:
            return r.status == 200
    except Exception:
        return False

def backup():
    config=json.loads((ROOT/'shared/portal.json').read_text(encoding='utf-8'))
    source=Path(config['PORTAL_DATA'])/'portal.sqlite3'
    target=ROOT/'backups'/('portal-'+dt.datetime.now().strftime('%Y%m%d')+'.sqlite3')
    if not source.exists() or target.exists(): return
    temp=target.with_suffix('.partial')
    with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as src, closing(sqlite3.connect(temp)) as dst:
        src.backup(dst)
        if dst.execute('PRAGMA integrity_check').fetchone()[0] != 'ok': raise RuntimeError('Backup integrity failed')
    temp.replace(target)
    logger.info('Daily SQLite backup verified: %s',target.name)

def main():
    lock=(ROOT/'shared/supervisor.lock').open('a+b')
    lock.seek(0);lock.write(b'1');lock.flush();lock.seek(0)
    try: msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    except OSError: return 0
    pointer=json.loads((ROOT/'current.json').read_text(encoding='utf-8'))
    release=(ROOT/'releases'/pointer['release']).resolve()
    if release.parent != (ROOT/'releases').resolve() or not (release/'portal/run.py').is_file():
        raise RuntimeError('Invalid release pointer')
    env={**os.environ,'PYTHONPATH':os.pathsep.join([str(ROOT/'venv/Lib/site-packages'),str(release/'backend'),str(release)]),
         'PYTHONDONTWRITEBYTECODE':'1','PYTHONUNBUFFERED':'1'}
    for key in list(env):
        if key.startswith('ENTTI_') or key.startswith('PORTAL_') or key in ('TUNNEL_TOKEN','TUNNEL_ORIGIN_CERT'):
            env.pop(key,None)
    commands={
        'api':[str(ROOT/'python/python.exe'),'-s','-m','portal.run','--config',str(ROOT/'shared/portal.json'),'--port','18087'],
        'tunnel':[str(ROOT/'tools/cloudflared.exe'),'tunnel','--no-autoupdate','--metrics','127.0.0.1:20242',
                  '--loglevel','warn','--protocol','http2','run','--token-file',str(ROOT/'shared/tunnel-token.txt')],
    }
    children={}; streams={}; failures={}; last_start={}; retry_at={}; restarts={}
    logger.info('Supervisor started, release=%s',pointer['release'])
    try:
        while not (ROOT/'shared/stop.request').exists():
            now=time.monotonic()
            for name,command in commands.items():
                if name == 'tunnel' and not (ROOT/'shared/tunnel-token.txt').exists(): continue
                process=children.get(name)
                if process is None or process.poll() is not None:
                    if now < retry_at.get(name,0): continue
                    if name in streams: streams[name].close()
                    streams[name]=(LOGS/(name+'-'+dt.datetime.now().strftime('%Y%m%d')+'.log')).open('a',encoding='utf-8')
                    process=subprocess.Popen(command,cwd=release,env=env,stdout=streams[name],stderr=streams[name],
                                             creationflags=subprocess.CREATE_NO_WINDOW)
                    children[name]=process;last_start[name]=now;failures[name]=0
                    restarts[name]=restarts.get(name,0)+1
                    retry_at[name]=now+min(300,10*restarts[name])
                    logger.info('Started %s pid=%s',name,process.pid)
                url='http://127.0.0.1:18087/portal-api/health' if name=='api' else 'http://127.0.0.1:20242/ready'
                if healthy(url): failures[name]=0;restarts[name]=0
                elif now-last_start[name]>45:
                    failures[name]=failures.get(name,0)+1
                    if failures[name]>=6:
                        logger.warning('Restarting unresponsive child %s pid=%s',name,process.pid)
                        process.terminate();process.wait(timeout=10)
            try: backup()
            except Exception as exc: logger.error('Backup failed: %s',type(exc).__name__)
            status=dict(release=pointer['release'],supervisor_pid=os.getpid(),updated_at=dt.datetime.now(dt.timezone.utc).isoformat(),
                children={n:dict(pid=p.pid,running=p.poll() is None) for n,p in children.items()})
            temporary=ROOT/'shared/runtime-status.tmp'
            temporary.write_text(json.dumps(status,indent=2),encoding='utf-8')
            temporary.replace(ROOT/'shared/runtime-status.json')
            time.sleep(10)
    finally:
        for name,process in children.items():
            if process.poll() is None:
                process.terminate();process.wait(timeout=10)
        for stream in streams.values():stream.close()
        lock.close()
        logger.info('Supervisor stopped')
    return 0

if __name__=='__main__':
    sys.exit(main())
