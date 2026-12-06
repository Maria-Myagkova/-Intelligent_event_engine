"""Access keys and server-side sessions for the Radar pilot."""
from collections import OrderedDict
from hashlib import sha256
from hmac import compare_digest
import re
from secrets import token_hex, token_urlsafe
from threading import Lock
from time import monotonic, time
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse


COOKIE = 'radar_session'
SESSION_SECONDS = 8 * 60 * 60
PREFIX = '/api/v1/access'
PUBLIC_ACCESS = {f'{PREFIX}/{action}' for action in ('session', 'login', 'demo', 'logout')}
DEMO_READ = re.compile(
    r'/api/v1/radar/(?:events(?:/[^/]+)?|companies(?:/\d{10,12}/(?:history|products))?'
    r'|priority/synthetic(?:/SYN-PSB-\d{6}/products)?)'
)
DEMO_ML_READ = {f'/api/v1/radar/ml/{path}' for path in ('benchmark', 'trigger-benchmark', 'fns-queue')}


def digest(value):
    return sha256(value.encode()).hexdigest()


class AccessStore:
    def __init__(self, store, admin_key, secure_cookie):
        self.store = store
        self.admin_digest = digest(admin_key) if admin_key and len(admin_key) >= 24 else None
        self.secure_cookie = secure_cookie
        self.attempts = OrderedDict()
        self.attempts_lock = Lock()
        with store.connection() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS access_keys (
                    id TEXT PRIMARY KEY, label TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
                    created_at INTEGER NOT NULL, revoked_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS access_sessions (
                    token_hash TEXT PRIMARY KEY, role TEXT NOT NULL, key_id TEXT, expires_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS access_sessions_key ON access_sessions(key_id);
            ''')

    def session(self, request):
        token = request.cookies.get(COOKIE, '')
        if not token or len(token) > 100:
            return None
        with self.store.connection() as db:
            row = db.execute('''SELECT s.role, s.key_id, k.label FROM access_sessions s
                LEFT JOIN access_keys k ON k.id=s.key_id
                WHERE s.token_hash=? AND s.expires_at>? AND
                (s.role!='employee' OR (k.id IS NOT NULL AND k.revoked_at IS NULL))''',
                             (digest(token), int(time()))).fetchone()
        return dict(row) if row else None

    def public_session(self, session=None):
        if not session:
            return {'role': 'anonymous', 'admin_available': self.admin_digest is not None}
        return {'role': session['role'], 'actor': session.get('key_id') or session['role'],
                'label': session.get('label')}

    def logout(self, request):
        token = request.cookies.get(COOKIE, '')
        if token and len(token) <= 100:
            with self.store.connection() as db:
                db.execute('DELETE FROM access_sessions WHERE token_hash=?', (digest(token),))

    def start(self, request, response, role, key_id=None, label=None):
        self.logout(request)
        token, now = token_urlsafe(32), int(time())
        with self.store.connection() as db:
            db.execute('DELETE FROM access_sessions WHERE expires_at<=?', (now,))
            db.execute('INSERT INTO access_sessions VALUES (?,?,?,?)', (digest(token), role, key_id, now + SESSION_SECONDS))
        response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True, samesite='strict',
                            secure=self.secure_cookie or request.url.scheme == 'https')
        return self.public_session({'role': role, 'key_id': key_id, 'label': label})

    def login(self, request, response, key, admin):
        peer = request.client.host if request.client else 'unknown'
        with self.attempts_lock:
            now = monotonic()
            while self.attempts and next(iter(self.attempts.values()))[0] <= now:
                self.attempts.popitem(last=False)
            expiry, count = self.attempts.get(peer, (now + 60, 0))
            if count >= 10:
                raise HTTPException(429, 'Слишком много попыток. Повторите через минуту.')
            self.attempts[peer] = (expiry, count + 1)
            if len(self.attempts) > 2048:
                self.attempts.popitem(last=False)

        value = key.strip()
        if admin:
            if assignment := re.fullmatch(r'RADAR_ADMIN_KEY\s*=\s*(.+)', value):
                value = assignment[1].strip()
            if len(value) >= 2 and value[0] in {'"', "'"} and value[-1] == value[0]:
                value = value[1:-1]
        token_hash = digest(value)
        if admin and self.admin_digest and compare_digest(self.admin_digest, token_hash):
            return self.start(request, response, 'admin')
        if not admin:
            with self.store.connection() as db:
                row = db.execute('SELECT id,label FROM access_keys WHERE token_hash=? AND revoked_at IS NULL',
                                 (token_hash,)).fetchone()
            if row:
                return self.start(request, response, 'employee', row['id'], row['label'])
        message = 'Неверный ключ администратора.' if admin else 'Ключ неверен или отозван.'
        raise HTTPException(401, message)

    def issue(self, label):
        key = 'psb_' + token_urlsafe(32)
        key_id = token_hex(12)
        created = int(time())
        with self.store.connection() as db:
            db.execute('INSERT INTO access_keys VALUES (?,?,?,?,NULL)', (key_id, label, digest(key), created))
        return {'id': key_id, 'label': label, 'created_at': created, 'key': key}

    def keys(self):
        with self.store.connection() as db:
            return [dict(row) for row in db.execute('''SELECT id,label,created_at,revoked_at FROM access_keys
                                                     ORDER BY created_at DESC, id''')]

    def revoke(self, key_id):
        with self.store.connection() as db:
            updated = db.execute('UPDATE access_keys SET revoked_at=? WHERE id=? AND revoked_at IS NULL',
                                 (int(time()), key_id))
            db.execute('DELETE FROM access_sessions WHERE key_id=?', (key_id,))
            return bool(updated.rowcount)


class Login(BaseModel):
    key: str = Field(min_length=1, max_length=256)
    admin: bool = False


class KeyRequest(BaseModel):
    label: str = Field(min_length=1, max_length=80)


router = APIRouter(prefix=PREFIX)


@router.get('/session')
def read_session(request: Request):
    return request.app.state.access.public_session(request.state.session)


@router.post('/login')
def login(credentials: Login, request: Request, response: Response):
    return request.app.state.access.login(request, response, credentials.key, credentials.admin)


@router.post('/demo')
def demo(request: Request, response: Response):
    return request.app.state.access.start(request, response, 'demo')


@router.post('/logout')
def logout(request: Request, response: Response):
    access = request.app.state.access
    access.logout(request)
    response.delete_cookie(COOKIE, httponly=True, samesite='strict',
                           secure=access.secure_cookie or request.url.scheme == 'https')
    return access.public_session()


@router.get('/keys')
def list_keys(request: Request):
    return request.app.state.access.keys()


@router.post('/keys', status_code=201)
def issue_key(payload: KeyRequest, request: Request):
    label = payload.label.strip()
    if not label:
        raise HTTPException(422, 'Укажите имя сотрудника или назначение ключа.')
    return request.app.state.access.issue(label)


@router.delete('/keys/{key_id}')
def revoke_key(key_id: str, request: Request):
    if not request.app.state.access.revoke(key_id):
        raise HTTPException(404, 'Активный ключ не найден.')
    return {'ok': True}


async def protect_api(request, call_next):
    path = request.url.path
    if not path.startswith('/api/'):
        return await call_next(request)
    if request.method not in {'GET', 'HEAD', 'OPTIONS'} and (origin := request.headers.get('origin')):
        try:
            target = urlsplit(origin)
        except ValueError:
            return JSONResponse({'detail': 'Некорректный адрес сайта.'}, status_code=403)
        if target.scheme not in {'http', 'https'} or target.netloc != request.url.netloc:
            return JSONResponse({'detail': 'Запрос с другого сайта отклонён.'}, status_code=403)
    access = request.app.state.access
    session = request.state.session = access.session(request)
    role = session['role'] if session else 'anonymous'
    request.state.demo = role == 'demo'
    if path not in PUBLIC_ACCESS:
        if role == 'anonymous':
            return JSONResponse({'detail': 'Войдите по ключу или откройте демо.'}, status_code=401)
        if path.startswith(f'{PREFIX}/keys') and role != 'admin':
            return JSONResponse({'detail': 'Требуется доступ администратора.'}, status_code=403)
        if role == 'demo' and (request.method != 'GET' or not (DEMO_READ.fullmatch(path) or path in DEMO_ML_READ)):
            return JSONResponse({'detail': 'В демо доступны лента и карточки из публичного среза.'}, status_code=403)
    response = await call_next(request)
    response.headers['Cache-Control'] = 'no-store'
    return response
