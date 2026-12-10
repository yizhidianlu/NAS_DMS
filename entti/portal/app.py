"""Separate internet-facing form service. Does NOT mount the NAS application.

Run from entti with PYTHONPATH=backend, uvicorn portal.app:app on loopback.
Credentials and the pairing key are runtime settings, never frontend assets.
"""
import datetime as dt
import hashlib
import hmac
import json
import os
import re
from pathlib import Path
import secrets
import sqlite3
import time
from contextlib import contextmanager

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.services.form_schema import compute_case, load_schema
from app.services.portal_protocol import MAX_BYTES, PROTOCOL, canonical, check_answers, digest, parse_file, seal, unseal
from app.services.portal_protocol import AUTO_PROTOCOL, pack_transfer, unpack_transfer, sign_transfer_row

app = FastAPI(title='ENT-TI 外网填写', docs_url=None, redoc_url=None, openapi_url=None)


def config():
    return dict(data=Path(os.environ.get('PORTAL_DATA', './portal-data')),
                key=os.environ.get('ENTTI_PORTAL_KEY', ''), site=os.environ.get('ENTTI_PORTAL_SITE_ID', ''),
                origin=os.environ.get('PORTAL_ORIGIN', '').rstrip('/'))


@contextmanager
def database():
    root = config()['data']
    root.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(root / 'portal.sqlite3', timeout=10) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA foreign_keys=ON')
        db.executescript('''
          CREATE TABLE IF NOT EXISTS accounts(
            username TEXT PRIMARY KEY, display_name TEXT NOT NULL, salt TEXT NOT NULL,
            password_hash TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
          CREATE TABLE IF NOT EXISTS sessions(
            token TEXT PRIMARY KEY, username TEXT NOT NULL REFERENCES accounts(username),
            csrf TEXT NOT NULL, expires REAL NOT NULL, writer TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS attempts(bucket TEXT NOT NULL, at REAL NOT NULL);
          CREATE INDEX IF NOT EXISTS ix_attempts ON attempts(bucket,at);
          CREATE TABLE IF NOT EXISTS forms(
            id TEXT PRIMARY KEY, base TEXT NOT NULL, info TEXT NOT NULL, answers TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 0, dirty INTEGER NOT NULL DEFAULT 0,
            editor TEXT, updated_at TEXT, locked INTEGER NOT NULL DEFAULT 0);
          CREATE TABLE IF NOT EXISTS events(
            id INTEGER PRIMARY KEY, at TEXT NOT NULL, actor TEXT NOT NULL,
            action TEXT NOT NULL, target TEXT);
        ''')
        if 'writer' not in {r[1] for r in db.execute('PRAGMA table_info(sessions)')}:
            db.execute("ALTER TABLE sessions ADD COLUMN writer TEXT NOT NULL DEFAULT '科室成员'")
        if 'transfer' not in {r[1] for r in db.execute('PRAGMA table_info(forms)')}:
            db.execute('ALTER TABLE forms ADD COLUMN transfer TEXT')
        yield db


def stamp():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')


def event(db, actor, action, target=None):
    db.execute('INSERT INTO events(at,actor,action,target) VALUES(?,?,?,?)', (stamp(), actor, action, target))


def password_hash(password, salt):
    return hashlib.scrypt(password.encode('utf-8'), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()


def set_account(username, display_name, password):
    if not username or len(password) < 12:
        raise ValueError('账号不可为空，密码至少 12 个字符')
    salt = secrets.token_hex(16)
    with database() as db:
        db.execute('INSERT INTO accounts VALUES(?,?,?,?,1) ON CONFLICT(username) DO UPDATE SET '
                   'display_name=excluded.display_name,salt=excluded.salt,password_hash=excluded.password_hash,active=1',
                   (username, display_name, salt, password_hash(password, salt)))
        db.execute('DELETE FROM sessions WHERE username=?', (username,))


def user(request: Request):
    token = request.cookies.get('entti_session', '')
    with database() as db:
        row = db.execute('SELECT s.*,s.writer AS display_name FROM sessions s JOIN accounts a ON a.username=s.username '
                         'WHERE token=? AND expires>? AND active=1',
                         (hashlib.sha256(token.encode()).hexdigest(), time.time())).fetchone()
        if not row:
            raise HTTPException(401, '请登录后继续填写')
        if request.method not in ('GET', 'HEAD') and not hmac.compare_digest(request.headers.get('x-csrf-token', ''), row['csrf']):
            raise HTTPException(403, '会话校验失败，请刷新页面')
        return dict(row)


@app.middleware('http')
async def protection(request, call_next):
    conf = config()
    if not conf['origin']:
        return JSONResponse({'detail': '网站尚未完成访问配置'}, status_code=503)
    if request.method not in ('GET', 'HEAD'):
        if request.headers.get('origin') != conf['origin']:
            return JSONResponse({'detail': '请求来源不正确'}, status_code=403)
    response = await call_next(request)
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    return response


async def body(request):
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > MAX_BYTES:
            raise HTTPException(413, '请求过大')
    try:
        return parse_file(raw)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.get('/portal-api/health')
def health():
    return {'ok': True, 'service': 'entti-forms', 'form_version': load_schema()['version'], 'handoff_protocol': AUTO_PROTOCOL}


@app.post('/portal-api/login')
async def login(request: Request, response: Response):
    data = await body(request)
    username = 'department'
    writer = str(data.get('display_name', '')).strip()
    if not 1 <= len(writer) <= 64 or any(ord(c) < 32 for c in writer):
        raise HTTPException(400, '请填写你的姓名（用于表单署名）')
    password = data.get('password', '')
    if not isinstance(password, str) or len(password) > 512:
        raise HTTPException(400, '密码格式不正确')
    now = time.time()
    # Persistent limiter: applies even with multiple workers or after a process restart.
    with database() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('DELETE FROM attempts WHERE at<?', (now-900,))
        buckets = ('account:' + username, 'ip:' + (request.client.host if request.client else 'unknown'))
        for bucket in buckets:
            if db.execute('SELECT count(*) FROM attempts WHERE bucket=?', (bucket,)).fetchone()[0] >= (10 if bucket.startswith('account:') else 60):
                raise HTTPException(429, '尝试次数较多，请 15 分钟后重试')
        db.executemany('INSERT INTO attempts VALUES(?,?)', [(b, now) for b in buckets])
        account = db.execute('SELECT * FROM accounts WHERE username=? AND active=1', (username,)).fetchone()
        db.commit()  # failed attempts must survive the subsequent HTTPException
        actual = password_hash(password, account['salt'] if account else '00'*16)
        if not account or not hmac.compare_digest(actual, account['password_hash']):
            raise HTTPException(401, '账号或密码不正确')
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        db.execute('DELETE FROM sessions WHERE expires<?', (now,))
        db.execute('INSERT INTO sessions(token,username,csrf,expires,writer) VALUES(?,?,?,?,?)',
                   (hashlib.sha256(token.encode()).hexdigest(), username, csrf, now+43200, writer))
        db.execute('DELETE FROM attempts WHERE bucket=?', ('account:'+username,))
        event(db, username, 'login')
    response.set_cookie('entti_session', token, httponly=True, secure=config()['origin'].startswith('https://'),
                        samesite='strict', max_age=43200, path='/')
    return dict(name=writer, csrf=csrf)


@app.get('/portal-api/session')
def session(who=Depends(user)):
    return dict(name=who['display_name'], csrf=who['csrf'])


@app.post('/portal-api/logout')
def logout(response: Response, who=Depends(user)):
    with database() as db:
        db.execute('DELETE FROM sessions WHERE token=?', (who['token'],))
    response.delete_cookie('entti_session', path='/')
    return {'ok': True}


@app.get('/portal-api/schema')
def schema(who=Depends(user)):
    return load_schema()


def form_dict(row):
    result = dict(row)
    result.pop('transfer',None)  # Handoff credentials stay in the backend, never the page API.
    result['info'], result['answers'] = json.loads(row['info']), json.loads(row['answers'])
    result['computed'] = compute_case(result['answers'])
    return result


@app.get('/portal-api/cases')
def cases(date: str, who=Depends(user)):
    try:
        dt.date.fromisoformat(date)
    except ValueError:
        raise HTTPException(400, '日期格式不正确')
    with database() as db:
        rows = db.execute("SELECT * FROM forms WHERE json_extract(info,'$.surgery_date')=? ORDER BY json_extract(info,'$.room'),id", (date,)).fetchall()
    return [form_dict(r) for r in rows]


@app.post('/portal-api/compute')
async def compute(request: Request, who=Depends(user)):
    try:
        return compute_case(check_answers(await body(request)))
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc))


@app.put('/portal-api/cases/{case_id}')
async def save(case_id: str, request: Request, who=Depends(user)):
    data = await body(request)
    try:
        answers = check_answers(data.get('answers'))
        computed = compute_case(answers)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc))
    with database() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM forms WHERE id=?', (case_id,)).fetchone()
        if not row:
            raise HTTPException(404, '病例已不存在')
        if type(data.get('revision')) is not int or row['revision'] != data['revision']:
            raise HTTPException(409, '另一设备或医生已保存更新。你的内容仍保留在本页，请先核对再重新加载。')
        info = json.loads(row['info'])
        for field in ('name', 'name_pinyin', 'surgery_date'):
            if answers.get(field) != info[field]:
                raise HTTPException(400, '病例身份由 NAS 登记维护')
        if (info['hospital_id'] or row['locked']) and answers.get('hospital_id') != info['hospital_id']:
            raise HTTPException(400, '已登记的住院号需在 NAS 修改')
        db.execute('UPDATE forms SET answers=?, revision=revision+1,dirty=1,editor=?,updated_at=? WHERE id=?',
                   (canonical(answers).decode(), who['display_name'], stamp(), case_id))
        event(db, who['username'], 'save', case_id)
        result = form_dict(db.execute('SELECT * FROM forms WHERE id=?', (case_id,)).fetchone())
    return result


@app.post('/portal-api/import')
async def import_assignments(request: Request, who=Depends(user)):
    conf = config()
    try:
        envelope=await body(request)
        automatic=isinstance(envelope,dict) and isinstance(envelope.get('payload'),dict) and envelope['payload'].get('protocol')==AUTO_PROTOCOL
        if automatic:
            payload=unpack_transfer(envelope,'assignment')
            if not isinstance(payload.get('site'),str) or not 16<=len(payload['site'])<=128:
                raise ValueError('文件缺少有效的来源标识，请重新导出')
        else:
            payload = unseal(envelope, conf['key'], 'assignment')
            if payload.get('site') != conf['site']:
                raise ValueError('NAS 配对标识不一致')
        for item in payload['rows']:
            if item.get('revoked') is True:
                if automatic:
                    raise ValueError('新版待填文件不能直接删除网站病例')
                continue
            if automatic and (not isinstance(item.get('capability'),str) or not re.fullmatch('[0-9a-f]{64}',item['capability'])):
                raise ValueError('文件缺少回传校验信息，请从 NAS 重新导出')
            check_answers(item['answers'])
            if not isinstance(item.get('info'),dict) or any(not isinstance(item['info'].get(k),str) for k in ('name','name_pinyin','surgery_date')):
                raise ValueError('病例身份字段不完整')
            dt.date.fromisoformat(item['info']['surgery_date'])
            if digest({k: item[k] for k in ('info', 'answers', 'case_id', 'pinyin_locked')}) != item['base']:
                raise ValueError('登记基线校验失败')
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(400, str(exc))
    with database() as db:
        db.execute('BEGIN IMMEDIATE')
        for item in payload['rows']:
            if item.get('revoked') is True:
                db.execute('DELETE FROM forms WHERE id=?', (item['id'],))
                event(db, 'nas', 'revoke', item['id'])
                continue
            old = db.execute('SELECT * FROM forms WHERE id=?', (item['id'],)).fetchone()
            transfer=dict(protocol=AUTO_PROTOCOL,site=payload['site'],capability=item['capability']) if automatic else None
            if old:
                prior=json.loads(old['transfer']) if old['transfer'] else None
                if prior and (not automatic or prior['site']!=payload['site']):
                    raise HTTPException(409,'病例来源不同，未覆盖网站内容')
                if automatic and not prior and any(json.loads(old['info']).get(k)!=item['info'].get(k) for k in ('name','hospital_id','surgery_date')):
                    raise HTTPException(409,'病例身份与网站已有内容不同，未覆盖')
                if prior and old['base']==item['base'] and prior['capability']!=transfer['capability']:
                    raise HTTPException(409,'回传校验信息已改变，请核对原待填文件')
            if old and old['base'] == item['base']:
                if automatic and not old['transfer']:
                    db.execute('UPDATE forms SET transfer=? WHERE id=?',(canonical(transfer).decode(),item['id']))
                if old['dirty'] and json.loads(old['answers'])==item['answers']:
                    db.execute('UPDATE forms SET dirty=0 WHERE id=?',(item['id'],))
                continue  # network retries never replace a doctor's draft
            if old and old['dirty'] and json.loads(old['answers']) != item['answers']:
                raise HTTPException(409, '网站有未回传修改')
            db.execute('INSERT INTO forms(id,base,info,answers,locked,transfer) VALUES(?,?,?,?,?,?) '
                'ON CONFLICT(id) DO UPDATE SET base=excluded.base,info=excluded.info,answers=excluded.answers,'
                'locked=excluded.locked,transfer=excluded.transfer,dirty=0,revision=forms.revision+1',
                (item['id'], item['base'], canonical(item['info']).decode(), canonical(item['answers']).decode(),
                 int(item['pinyin_locked']),canonical(transfer).decode() if transfer else None))
            event(db, 'nas', 'sync', item['id'])
    return {'accepted': [r['id'] for r in payload['rows']],
            'dates': sorted({r['info']['surgery_date'] for r in payload['rows'] if not r.get('revoked')})}


@app.post('/portal-api/export')
async def export(request: Request, who=Depends(user)):
    data = await body(request)
    ids = data.get('ids')
    if not isinstance(ids, list) or not ids or len(ids) > 500 or any(not isinstance(x, str) for x in ids) or len(set(ids)) != len(ids):
        raise HTTPException(400, '请选择需要回传的病例')
    rows = []
    modes=set()
    with database() as db:
        for case_id in ids:
            row = db.execute('SELECT * FROM forms WHERE id=?', (case_id,)).fetchone()
            if not row:
                raise HTTPException(404, '病例不存在')
            if not row['dirty']:
                continue
            outgoing=dict(id=row['id'], base=row['base'], revision=row['revision'],
                             answers=json.loads(row['answers']), editor=row['editor'], updated_at=row['updated_at'])
            if row['transfer']:
                transfer=json.loads(row['transfer']);modes.add(AUTO_PROTOCOL)
                outgoing['site']=transfer['site']
                outgoing=sign_transfer_row(outgoing,transfer['capability'],load_schema()['version'])
            else:
                modes.add(PROTOCOL)
            rows.append(outgoing)
        if not rows:
            raise HTTPException(400, '没有已保存且待回传的内容')
        if len(modes)>1:
            raise HTTPException(400,'选中病例包含新旧两种交接方式，请从 NAS 重新导出当日待填表单并导入网站后再导出')
        event(db, who['username'], 'export', str(len(rows)))
    conf = config()
    if modes=={AUTO_PROTOCOL}:
        return pack_transfer(dict(protocol=AUTO_PROTOCOL,kind='return',form_version=load_schema()['version'],exported_at=stamp(),rows=rows))
    if len(conf['key'])<32:
        raise HTTPException(400,'这些是旧版配对病例，请从 NAS 重新导出新版待填表单后继续')
    return seal(dict(protocol=PROTOCOL, kind='return', site=conf['site'], form_version=load_schema()['version'],
                     exported_at=stamp(), rows=rows), conf['key'])


static_root = Path(__file__).resolve().parents[1] / 'frontend' / 'dist-portal'
if static_root.exists():
    app.mount('/assets', StaticFiles(directory=static_root / 'assets'), name='assets')

@app.get('/')
def index():
    if not (static_root / 'portal.html').is_file():
        raise HTTPException(503, '网站前端尚未构建')
    return FileResponse(static_root / 'portal.html')
