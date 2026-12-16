#!/usr/bin/env python3
"""
blitz.cloud 网关
- token 认证（所有接口）
- HTTP CONNECT 代理（给 sing-box 用）
- tailscale / easytier / usque 生命周期管理
- 系统探针
"""
import base64, json, os, platform, shutil, socket, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = os.environ.get('GATEWAY_TOKEN', '')
if not TOKEN:
    print('FATAL: GATEWAY_TOKEN not set', flush=True)
    sys.exit(1)

BIN = '/opt/bin'
STATE = '/app/state'
os.makedirs(STATE, exist_ok=True)
os.makedirs(BIN, exist_ok=True)

PROCS = {}   # name -> subprocess.Popen


def run(cmd, timeout=15, cwd=None):
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                           timeout=timeout, cwd=cwd)
        return ((r.stdout or '') + (r.stderr or '')).strip()[:8000]
    except Exception as e:
        return 'ERR: %s' % e


def read(path, limit=3000):
    try:
        with open(path, 'r', errors='ignore') as f:
            return f.read()[:limit].strip()
    except Exception as e:
        return 'ERR: %s' % e


def alive(name):
    p = PROCS.get(name)
    if p is None:
        return False
    return p.poll() is None


def start(name, argv, logname=None, env=None):
    if alive(name):
        return {'ok': True, 'msg': 'already running', 'pid': PROCS[name].pid}
    try:
        logf = open(os.path.join(STATE, (logname or name) + '.log'), 'ab')
        e = dict(os.environ)
        if env:
            e.update(env)
        p = subprocess.Popen(argv, stdout=logf, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, env=e, start_new_session=True)
        PROCS[name] = p
        time.sleep(1.5)
        ok = p.poll() is None
        return {'ok': ok, 'pid': p.pid,
                'log': '' if ok else read(os.path.join(STATE, (logname or name) + '.log'), 1200)}
    except Exception as ex:
        return {'ok': False, 'msg': str(ex)}


def stop(name):
    p = PROCS.pop(name, None)
    if not p:
        return {'ok': True, 'msg': 'not running'}
    try:
        p.terminate()
        p.wait(timeout=10)
    except Exception:
        try:
            p.kill()
        except Exception:
            pass
    return {'ok': True}


def probe():
    d = {}
    d['hostname'] = socket.gethostname()
    d['kernel'] = platform.release()
    d['arch'] = platform.machine()
    d['time'] = time.strftime('%Y-%m-%d %H:%M:%S %Z')
    d['distro'] = run("grep PRETTY_NAME /etc/os-release | cut -d= -f2")
    d['python'] = sys.version.split()[0]
    d['uid'] = os.getuid()
    d['whoami'] = run('id')
    d['caps'] = [l for l in read('/proc/self/status').split('\n')
                 if l.startswith(('Cap', 'Seccomp', 'NoNewPrivs'))]
    d['cpu_count'] = os.cpu_count()
    d['loadavg'] = read('/proc/loadavg')
    d['meminfo'] = run('free -m')
    d['df'] = run('df -h / /tmp 2>/dev/null')
    d['net'] = {
        'ipify_v4': run('curl -4 -sS -m 8 https://api.ipify.org 2>/dev/null'),
        'ipify_v6': run('curl -6 -sS -m 8 https://api64.ipify.org 2>/dev/null'),
        'ifconfig_co': run('curl -sS -m 8 https://ifconfig.co/json 2>/dev/null | head -c 600'),
        'interfaces': run("ip -4 addr show 2>/dev/null | grep -E 'inet ' "),
        'dns': read('/etc/resolv.conf', 400),
    }
    d['tools'] = {t: shutil.which(t) for t in
                  ['python3', 'tailscale', 'tailscaled', 'easytier-core', 'easytier-cli',
                   'usque', 'curl', 'ip', 'bash', 'socat', 'nc', 'ss']}
    d['daemons'] = {n: alive(n) for n in ['tailscaled', 'easytier', 'usque-socks', 'usque-conn']}
    d['tun'] = {'exists': os.path.exists('/dev/net/tun'),
                'ls': run('ls -l /dev/net/ 2>&1')}
    return d


class H(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    # ---------- 认证 ----------
    def auth_ok(self):
        # 1) Proxy-Authorization（CONNECT 用）
        pa = self.headers.get('Proxy-Authorization', '')
        if pa.startswith('Basic '):
            try:
                u, p = base64.b64decode(pa[6:]).decode().split(':', 1)
                if p == TOKEN:
                    return True
            except Exception:
                pass
        # 2) Authorization
        au = self.headers.get('Authorization', '')
        if au.startswith('Bearer ') and au[7:] == TOKEN:
            return True
        # 3) ?token=
        if 'token=' in self.path:
            from urllib.parse import urlsplit, parse_qs
            if parse_qs(urlsplit(self.path).query).get('token', [''])[0] == TOKEN:
                return True
        return False

    def _send(self, code, body, ctype='application/json; charset=utf-8'):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False, indent=2)
        raw = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    # ---------- CONNECT 代理 ----------
    def do_CONNECT(self):
        if not self.auth_ok():
            self.send_response(407)
            self.send_header('Proxy-Authenticate', 'Basic realm="blitz"')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        host, _, port = self.path.partition(':')
        port = int(port or 443)
        try:
            upstream = socket.create_connection((host, port), timeout=20)
        except Exception as e:
            self.send_response(502)
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        self.send_response(200, 'Connection Established')
        self.end_headers()
        self.wfile.flush()

        def pipe(a, b):
            try:
                while True:
                    data = a.recv(65536)
                    if not data:
                        break
                    b.sendall(data)
            except Exception:
                pass
            finally:
                try:
                    b.shutdown(socket.SHUT_WR)
                except Exception:
                    pass

        t = threading.Thread(target=pipe, args=(self.connection, upstream), daemon=True)
        t.start()
        pipe(upstream, self.connection)
        upstream.close()

    # ---------- GET ----------
    def do_GET(self):
        from urllib.parse import urlsplit, parse_qs
        u = urlsplit(self.path)
        q = parse_qs(u.query)
        path = u.path

        if not self.auth_ok():
            self._send(401, {'error': 'unauthorized'})
            return

        if path == '/health':
            self._send(200, 'ok', 'text/plain'); return

        if path in ('/', '/probe'):
            self._send(200, probe()); return

        if path == '/exec':
            cmd = q.get('cmd', [''])[0]
            if not cmd:
                self._send(400, {'error': 'missing cmd'}); return
            tmo = int(q.get('timeout', ['20'])[0])
            self._send(200, {'cmd': cmd, 'out': run(cmd, timeout=tmo)}); return

        if path == '/ts/status':
            self._send(200, {'out': run(f'{BIN}/tailscale --socket={STATE}/ts.sock status --json 2>&1 | head -c 4000'),
                             'ip': run(f'{BIN}/tailscale --socket={STATE}/ts.sock ip -4 2>&1')}); return

        if path == '/et/status':
            self._send(200, {'out': run(f'{BIN}/easytier-cli -p 127.0.0.1:15888 peer 2>&1 | head -40')}); return

        if path == '/usque/status':
            self._send(200, {'out': run('ps aux | grep -E "[u]sque" | head -5'),
                             'log': read(os.path.join(STATE, 'usque.log'), 2000)}); return

        if path == '/logs':
            name = q.get('name', ['gateway'])[0]
            self._send(200, {'log': read(os.path.join(STATE, name + '.log'), 6000),
                             'daemons': {n: alive(n) for n in PROCS}}); return

        self._send(404, {'error': 'not found'})

    # ---------- POST ----------
    def do_POST(self):
        from urllib.parse import urlsplit, parse_qs
        u = urlsplit(self.path)
        q = parse_qs(u.query)
        if not self.auth_ok():
            self._send(401, {'error': 'unauthorized'}); return

        p = u.path
        if p == '/ts/up':
            r = start('tailscaled', [f'{BIN}/tailscaled',
                                     '--tun=userspace-networking',
                                     f'--state={STATE}/ts.state',
                                     f'--socket={STATE}/ts.sock',
                                     '--port=0'], 'tailscaled')
            time.sleep(2)
            if r.get('ok'):
                r['up'] = run(f'{BIN}/tailscale --socket={STATE}/ts.sock up --hostname blitz-de --accept-routes --timeout=15s 2>&1', 40)
            self._send(200, r); return

        if p == '/ts/down':
            self._send(200, stop('tailscaled')); return

        if p == '/et/up':
            r = start('easytier', [f'{BIN}/easytier-core',
                                   '--network-name', 'oclab',
                                   '--network-secret', os.environ.get('ET_SECRET', ''),
                                   '-p', 'udp://nl-ams01.altare.global:25433',
                                   '--hostname', 'blitz-de',
                                   '--no-listener',
                                   '--rpc-portal', '127.0.0.1:15888'], 'easytier')
            self._send(200, r); return

        if p == '/et/down':
            self._send(200, stop('easytier')); return

        if p == '/usque/up':
            mode = q.get('mode', ['socks'])[0]
            argv = [f'{BIN}/usque', 'socks',
                    f'-P', '{STATE}/usque.json'.replace('{STATE}', STATE),
                    '-p', '1080',
                    '--bind', '127.0.0.1']
            r = start('usque-socks', argv, 'usque')
            self._send(200, r); return

        if p == '/usque/down':
            self._send(200, stop('usque-socks')); return

        self._send(404, {'error': 'not found'})

    def log_message(self, *a):
        pass


if __name__ == '__main__':
    port = int(os.environ.get('PORT', '8080'))
    print('gateway on 0.0.0.0:%d' % port, flush=True)
    ThreadingHTTPServer(('0.0.0.0', port), H).serve_forever()
