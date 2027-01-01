#!/usr/bin/env python3
"""
墨圈 MoCircle — 中文内容打赏社区（Python 标准库版）
与 server.js 逻辑一致的 WSGI 移植，零第三方依赖，适配 PythonAnywhere 免费层。
"""
import io
import json
import mimetypes
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
PUBLIC_DIR = BASE_DIR / 'public'
DATA_DIR = BASE_DIR / 'data'
DB_FILE = DATA_DIR / 'db.json'
SEED_FILE = DATA_DIR / 'seed.json'

ENV = dict(os.environ)
PI_API_BASE = ENV.get('PI_API_BASE', 'https://api.minepi.com/v2')
_E1 = 'PI' + chr(95) + 'API' + chr(95) + 'KEY'
_v = ENV.get(_E1, '')
PI_API_KEY = _v
if not PI_API_KEY:
    _kf = Path.home() / 'pi_key.txt'
    if _kf.exists():
        PI_API_KEY = _kf.read_text(encoding='utf-8').strip()
SANDBOX = ENV.get('SANDBOX', 'true').lower() != 'false'
DEV_MODE = ENV.get('DEV_MODE', '').lower() == 'true'

# ---------- 存储（JSON 文件 + 线程锁） ----------
_lock = threading.Lock()


def _now_iso():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def _load_db():
    if DB_FILE.exists():
        return json.loads(DB_FILE.read_text(encoding='utf-8'))
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db = json.loads(SEED_FILE.read_text(encoding='utf-8'))
    DB_FILE.write_text(json.dumps(db, ensure_ascii=False, indent=2), encoding='utf-8')
    return db


_db = _load_db()


def _save_db():
    with _lock:
        tmp = DB_FILE.with_suffix('.tmp')
        tmp.write_text(json.dumps(_db, ensure_ascii=False, indent=2), encoding='utf-8')
        tmp.replace(DB_FILE)


# ---------- Pi Platform API ----------
def pi_fetch(path, method='GET', body=None, timeout=12):
    """Server API Key 认证的平台 API 调用。返回 (ok, status, data)。"""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(PI_API_BASE + path, data=data, method=method)
    req.add_header('Authorization', 'Key ' + PI_API_KEY)
    req.add_header('Content-Type', 'application/json')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode('utf-8', 'replace')
            try:
                return True, r.status, json.loads(raw)
            except json.JSONDecodeError:
                return True, r.status, {'raw': raw}
    except urllib.error.HTTPError as e:
        raw = e.read().decode('utf-8', 'replace')
        try:
            return False, e.code, json.loads(raw)
        except json.JSONDecodeError:
            return False, e.code, {'raw': raw}


def verify_access_token(access_token):
    req = urllib.request.Request(PI_API_BASE + '/me')
    req.add_header('Authorization', 'Bearer ' + access_token)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None


def notify_user(uid, title, body_text):
    """应用内通知（尽力而为，失败不抛，不影响已确认的支付）。"""
    if not PI_API_KEY:
        return
    try:
        pi_fetch('/in_app_notifications/notify', 'POST', {
            'notification': {'alert': title, 'body': body_text, 'data': {'t': 'tip'}},
            'user_uids': [uid],
            'subroute': '/',
        })
    except Exception:
        pass


# ---------- 会话 ----------
_sessions = {}


def _new_session(uid, username):
    tok = uuid.uuid4().hex + uuid.uuid4().hex
    _sessions[tok] = {'uid': uid, 'username': username}
    return tok


def _session_from_environ(environ):
    auth = environ.get('HTTP_AUTHORIZATION', '') or environ.get('Authorization', '')
    if auth.startswith('Bearer '):
        return _sessions.get(auth[7:])
    return None


def _ensure_user(me):
    u = _db['users'].get(me['uid'])
    if not u:
        u = {'uid': me['uid'], 'username': me.get('username', ''),
             'createdAt': _now_iso(), 'earned': 0, 'pending': 0}
        _db['users'][me['uid']] = u
        _save_db()
    return u


# ---------- 业务辅助 ----------
def _public_post(p):
    return {
        'id': p['id'], 'authorUid': p['authorUid'], 'authorName': p['authorName'],
        'content': p['content'], 'createdAt': p['createdAt'],
        'likes': len(p.get('likes', [])), 'tipTotal': p.get('tipTotal', 0),
        'tipCount': p.get('tipCount', 0),
    }


def _list_posts():
    posts = _db['posts'][:]
    posts.sort(key=lambda p: p['createdAt'], reverse=True)
    posts.sort(key=lambda p: -p.get('tipTotal', 0))
    return posts


def _get_post(post_id):
    return next((p for p in _db['posts'] if p['id'] == post_id), None)


def _enc(pid):
    return urllib.parse.quote(pid, safe='')


# ---------- 路由处理（统一返回 (status, dict)） ----------
def r_config(ctx):
    return 200, {'sandbox': SANDBOX, 'devMode': DEV_MODE, 'appName': '墨圈 MoCircle'}


def _raw_probe(url, use_env_proxy, timeout=10):
    """原始探测：可选是否遵循环境代理。返回 (ok, info)。"""
    req = urllib.request.Request(url, headers={'User-Agent': 'mocircle-netcheck'})
    opener = urllib.request.build_opener() if use_env_proxy else \
        urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as r:
            return True, f'HTTP {r.status}'
    except urllib.error.HTTPError as e:
        return True, f'HTTP {e.code} (网络可达)'
    except Exception as e:
        return False, f'{type(e).__name__}: {e}'


def r_netcheck(ctx):
    out = {}
    # 直连（绕过环境代理）
    out['direct_github'] = _raw_probe('https://api.github.com/', False)
    out['direct_minepi'] = _raw_probe('https://api.minepi.com/v2/me', False)
    # 遵循环境代理（PA 默认行为）
    out['env_proxy_minepi'] = _raw_probe('https://api.minepi.com/v2/me', True)
    out['env_proxy_github'] = _raw_probe('https://api.github.com/', True)
    out['proxy_env'] = {k: v for k, v in ENV.items() if 'proxy' in k.lower()}
    # 原样：用 pi_fetch 试 Key
    try:
        ok, status, _ = pi_fetch('/payments/incomplete_server_payments')
        out['key_test'] = {'reachable': True, 'keyAccepted': ok, 'status': status}
    except Exception as e:
        out['key_test'] = {'reachable': False, 'error': f'{type(e).__name__}: {e}'}
    return 200, out


def r_auth_verify(ctx):
    at = (ctx['body'] or {}).get('accessToken')
    if not at:
        return 400, {'error': '缺少 accessToken'}
    me = verify_access_token(at)
    if not me or not me.get('uid'):
        return 401, {'error': 'accessToken 校验失败'}
    u = _ensure_user(me)
    return 200, {'token': _new_session(u['uid'], u['username']),
                 'user': {'uid': u['uid'], 'username': u['username']}}


def r_dev_login(ctx):
    if not DEV_MODE:
        return 404, {'error': 'not found'}
    username = ((ctx['body'] or {}).get('username') or '').strip()
    if not username:
        return 400, {'error': '需要用户名'}
    uid = 'dev-' + uuid.uuid5(uuid.NAMESPACE_DNS, username).hex[:12]
    _ensure_user({'uid': uid, 'username': username})
    return 200, {'token': _new_session(uid, username),
                 'user': {'uid': uid, 'username': username}, 'dev': True}


def r_posts_list(ctx):
    q = ctx['query']
    limit = min(int(q.get('limit', ['20'])[0]), 50)
    offset = int(q.get('offset', ['0'])[0])
    posts = _list_posts()
    return 200, {'posts': [_public_post(p) for p in posts[offset:offset + limit]],
                 'total': len(posts)}


def r_posts_create(ctx):
    s = ctx['session']
    if not s:
        return 401, {'error': '未登录'}
    content = ((ctx['body'] or {}).get('content') or '').strip()
    if not content or len(content) > 2000:
        return 400, {'error': '正文需为 1-2000 字'}
    post = {
        'id': 'p' + format(int(time.time() * 1000), 'x') + uuid.uuid4().hex[:6],
        'authorUid': s['uid'], 'authorName': s['username'], 'content': content,
        'createdAt': _now_iso(), 'likes': [], 'tipTotal': 0, 'tipCount': 0,
    }
    _db['posts'].append(post)
    _save_db()
    return 200, {'post': _public_post(post)}


def r_post_like(ctx):
    s = ctx['session']
    if not s:
        return 401, {'error': '未登录'}
    post = _get_post(ctx['groups'][0])
    if not post:
        return 404, {'error': '帖子不存在'}
    likes = post.setdefault('likes', [])
    uid = s['uid']
    if uid in likes:
        likes.remove(uid)
    else:
        likes.append(uid)
    _save_db()
    return 200, {'likes': len(likes)}


def r_tips_approve(ctx):
    s = ctx['session']
    if not s:
        return 401, {'error': '未登录'}
    payment_id = (ctx['body'] or {}).get('paymentId')
    if not payment_id:
        return 400, {'error': '缺少 paymentId'}
    ok, status, payment = pi_fetch('/payments/' + _enc(payment_id))
    if not ok:
        return 402, {'error': '在 Pi 服务器上未找到该支付', 'detail': payment}
    meta = payment.get('metadata') or {}
    if meta.get('type') != 'tip':
        return 400, {'error': '不是打赏支付'}
    post = _get_post(meta.get('post_id'))
    if not post:
        return 400, {'error': '帖子不存在'}
    amount = float(payment.get('amount', 0))
    if amount not in (1.0, 3.0, 5.0, 10.0):
        return 400, {'error': '打赏金额不合法'}
    if payment_id not in _db['tips']:
        _db['tips'][payment_id] = {
            'paymentId': payment_id, 'postId': post['id'],
            'fromUid': s['uid'], 'fromName': s['username'],
            'toUid': post['authorUid'], 'toName': post['authorName'],
            'amount': amount, 'createdAt': _now_iso(), 'status': 'approved',
        }
        _save_db()
    ok, status, data = pi_fetch('/payments/' + _enc(payment_id) + '/approve', 'POST')
    if not ok:
        return 502, {'error': 'Pi 服务器批准失败', 'detail': data}
    return 200, {'ok': True}


def r_tips_complete(ctx):
    s = ctx['session']
    if not s:
        return 401, {'error': '未登录'}
    payment_id = (ctx['body'] or {}).get('paymentId')
    txid = (ctx['body'] or {}).get('txid')
    if not payment_id or not txid:
        return 400, {'error': '缺少 paymentId 或 txid'}
    tip = _db['tips'].get(payment_id)
    if not tip:
        return 404, {'error': '无此打赏记录（请先 approve）'}
    if tip.get('status') == 'completed':
        return 200, {'ok': True, 'already': True}
    ok, status, data = pi_fetch('/payments/' + _enc(payment_id) + '/complete',
                                'POST', {'txid': txid})
    if not ok:
        return 502, {'error': 'Pi 服务器完成确认失败', 'detail': data}
    post = _get_post(tip['postId'])
    if post:
        post['tipTotal'] = round(post.get('tipTotal', 0) + tip['amount'], 2)
        post['tipCount'] = post.get('tipCount', 0) + 1
    creator = _db['users'].get(tip['toUid'])
    if creator:
        creator['pending'] = round(creator.get('pending', 0) + tip['amount'], 2)
        creator['earned'] = round(creator.get('earned', 0) + tip['amount'], 2)
    tip['status'] = 'completed'
    tip['txid'] = txid
    _save_db()
    notify_user(tip['toUid'], '收到新打赏 🎉',
                f"{tip['fromName']} 打赏了你的帖子 {tip['amount']} Pi")
    return 200, {'ok': True}


def r_tips_recover(ctx):
    s = ctx['session']
    if not s:
        return 401, {'error': '未登录'}
    payment_id = (ctx['body'] or {}).get('paymentId')
    if not payment_id:
        return 400, {'error': '缺少 paymentId'}
    ok, status, p = pi_fetch('/payments/' + _enc(payment_id))
    if not ok:
        return 404, {'error': '未找到支付'}
    tx = p.get('transaction') or {}
    flags = p.get('status') or {}
    if tx.get('txid') and not flags.get('developer_completed'):
        ok2, _, _ = pi_fetch('/payments/' + _enc(payment_id) + '/complete', 'POST', {'txid': tx['txid']})
        return 200, {'recovered': 'completed', 'ok': ok2}
    pi_fetch('/payments/' + _enc(payment_id) + '/cancel', 'POST')
    return 200, {'recovered': 'cancelled'}


def r_tips_dev_complete(ctx):
    if not DEV_MODE:
        return 404, {'error': 'not found'}
    s = ctx['session']
    if not s:
        return 401, {'error': '未登录'}
    body = ctx['body'] or {}
    post = _get_post(body.get('postId'))
    if not post:
        return 404, {'error': '帖子不存在'}
    amount = float(body.get('amount', 0))
    if amount not in (1.0, 3.0, 5.0, 10.0):
        return 400, {'error': '金额不合法'}
    pid = 'dev-' + format(int(time.time() * 1000), 'x') + uuid.uuid4().hex[:6]
    _db['tips'][pid] = {
        'paymentId': pid, 'postId': post['id'],
        'fromUid': s['uid'], 'fromName': s['username'],
        'toUid': post['authorUid'], 'toName': post['authorName'],
        'amount': amount, 'createdAt': _now_iso(), 'status': 'completed',
    }
    post['tipTotal'] = round(post.get('tipTotal', 0) + amount, 2)
    post['tipCount'] = post.get('tipCount', 0) + 1
    creator = _db['users'].get(post['authorUid'])
    if creator:
        creator['pending'] = round(creator.get('pending', 0) + amount, 2)
        creator['earned'] = round(creator.get('earned', 0) + amount, 2)
    _save_db()
    return 200, {'ok': True}


def r_leaderboard(ctx):
    creators = sorted(
        [{'username': u['username'], 'earned': u.get('earned', 0)}
         for u in _db['users'].values() if u.get('earned', 0) > 0],
        key=lambda x: -x['earned'])[:10]
    sums = {}
    for t in _db['tips'].values():
        if t.get('status') != 'completed':
            continue
        e = sums.setdefault(t['fromUid'], {'username': t['fromName'], 'total': 0})
        e['total'] = round(e['total'] + t['amount'], 2)
    tippers = sorted(sums.values(), key=lambda x: -x['total'])[:10]
    return 200, {'creators': creators, 'tippers': tippers}


_ROUTES = [
    ('GET', r'^/api/config$', r_config),
    ('GET', r'^/api/net-check$', r_netcheck),
    ('POST', r'^/api/auth/verify$', r_auth_verify),
    ('POST', r'^/api/auth/dev-login$', r_dev_login),
    ('GET', r'^/api/posts$', r_posts_list),
    ('POST', r'^/api/posts$', r_posts_create),
    ('POST', r'^/api/posts/([^/]+)/like$', r_post_like),
    ('POST', r'^/api/tips/approve$', r_tips_approve),
    ('POST', r'^/api/tips/complete$', r_tips_complete),
    ('POST', r'^/api/tips/recover$', r_tips_recover),
    ('POST', r'^/api/tips/dev-complete$', r_tips_dev_complete),
    ('GET', r'^/api/leaderboard$', r_leaderboard),
]


# ---------- 静态文件 ----------
def serve_static(path):
    if path == '/':
        path = '/index.html'
    root = PUBLIC_DIR.resolve()
    fp = (PUBLIC_DIR / path.lstrip('/')).resolve()
    if not str(fp).startswith(str(root)) or not fp.is_file():
        return None
    ctype = mimetypes.guess_type(str(fp))[0] or 'application/octet-stream'
    if ctype.startswith('text/') or ctype == 'application/javascript':
        ctype += '; charset=utf-8'
    data = fp.read_bytes()
    return ctype, data


# ---------- WSGI 入口 ----------
_REASONS = {200: '200 OK', 400: '400 Bad Request', 401: '401 Unauthorized',
            402: '402 Payment Required', 404: '404 Not Found', 502: '502 Bad Gateway'}


_CORS_ORIGINS = {'https://yyc9494740.github.io', 'http://localhost:3902'}


def app(environ, start_response):
    path = environ.get('PATH_INFO', '/')
    method = environ.get('REQUEST_METHOD', 'GET').upper()
    origin = environ.get('HTTP_ORIGIN', '')

    def _cors(extra=None):
        h = []
        if origin in _CORS_ORIGINS:
            h += [('Access-Control-Allow-Origin', origin), ('Vary', 'Origin')]
        return (h or []) + (extra or [])

    if method == 'OPTIONS' and path.startswith('/api/'):
        start_response('204 No Content',
                       _cors([('Access-Control-Allow-Methods', 'GET, POST, PUT, DELETE, OPTIONS'),
                              ('Access-Control-Allow-Headers', 'Authorization, Content-Type'),
                              ('Access-Control-Max-Age', '86400'),
                              ('Content-Length', '0')]))
        return [b'']

    if path.startswith('/api/'):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(environ.get('QUERY_STRING', '')).query)
        body = None
        if method == 'POST':
            try:
                length = int(environ.get('CONTENT_LENGTH') or 0)
                if length:
                    body = json.loads(environ['wsgi.input'].read(length).decode('utf-8'))
            except Exception:
                body = None
        session = _session_from_environ(environ)
        for m, pat, fn in _ROUTES:
            if m != method:
                continue
            mt = re.match(pat, path)
            if mt:
                status, obj = fn({'session': session, 'body': body, 'query': query,
                                  'groups': list(mt.groups())})
                data = json.dumps(obj, ensure_ascii=False).encode('utf-8')
                start_response(_REASONS.get(status, f'{status} Error'),
                               _cors([('Content-Type', 'application/json; charset=utf-8'),
                                      ('Content-Length', str(len(data)))]))
                return [data]
        data = json.dumps({'error': 'not found'}, ensure_ascii=False).encode()
        start_response('404 Not Found',
                       _cors([('Content-Type', 'application/json; charset=utf-8'),
                              ('Content-Length', str(len(data)))]))
        return [data]

    res = serve_static(path)
    if res:
        ctype, data = res
        start_response('200 OK', [('Content-Type', ctype), ('Content-Length', str(len(data)))])
        return [data]
    start_response('404 Not Found', [('Content-Length', '9')])
    return [b'not found']


if __name__ == '__main__':
    from wsgiref.simple_server import make_server, WSGIRequestHandler, WSGIServer
    from socketserver import ThreadingMixIn

    class ThreadedWSGIServer(ThreadingMixIn, WSGIServer):
        daemon_threads = True

    class QuietHandler(WSGIRequestHandler):
        def log_message(self, *a):
            pass

    port = int(ENV.get('PORT', '3902'))
    print(f'墨圈(Python) 开发服务器: http://localhost:{port} (sandbox={SANDBOX}, dev={DEV_MODE})')
    make_server('0.0.0.0', port, app, ThreadedWSGIServer, handler_class=QuietHandler).serve_forever()
