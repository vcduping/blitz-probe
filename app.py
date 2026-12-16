#!/usr/bin/env python3
"""
blitz.cloud 网关（aiohttp，单端口同时提供 HTTP API 与 WebSocket 隧道）
"""
import asyncio, base64, json, os, platform, shutil, socket, struct, subprocess, sys, time
from urllib.parse import urlsplit, parse_qs

try:
    import aiohttp
    from aiohttp import web
except ImportError:
    print('FATAL: aiohttp missing', flush=True)
    sys.exit(1)

TOKEN = os.environ.get('GATEWAY_TOKEN', '')
if not TOKEN:
    print('FATAL: GATEWAY_TOKEN not set', flush=True)
    sys.exit(1)

BIN = '/opt/bin'
STATE = '/app/state'
os.makedirs(STATE, exist_ok=True)
PROCS = {}


def run(cmd, timeout=20):
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return ((r.stdout or '') + (r.stderr or '')).strip()[:8000]
    except Exception as e:
        return 'ERR: %s' % e


def read(path, limit=4000):
    try:
        with open(path, 'r', errors='ignore') as f:
            return f.read()[:limit].strip()
    except Exception as e:
        return 'ERR: %s' % e


def alive(name):
    p = PROCS.get(name)
    return p is not None and p.poll() is None


def start(name, argv, logname=None):
    if alive(name):
        return {'ok': True, 'msg': 'already running', 'pid': PROCS[name].pid}
    try:
        logf = open(os.path.join(STATE, (logname or name) + '.log'), 'ab')
        p = subprocess.Popen(argv, stdout=logf, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, start_new_session=True)
        PROCS[name] = p
        time.sleep(1.5)
        ok = p.poll() is None
        return {'ok': ok, 'pid': p.pid,
                'log': '' if ok else read(os.path.join(STATE, (logname or name) + '.log'), 1200)}
    except Exception as e:
        return {'ok': False, 'msg': str(e)}


def stop(name):
    p = PROCS.pop(name, None)
    if not p:
        return {'ok': True, 'msg': 'not running'}
    try:
        p.terminate(); p.wait(timeout=10)
    except Exception:
        try: p.kill()
        except Exception: pass
    return {'ok': True}


def authed(request):
    q = parse_qs(urlsplit(request.path_qs).query)
    if q.get('token', [''])[0] == TOKEN:
        return True
    au = request.headers.get('Authorization', '')
    if au.startswith('Bearer ') and au[7:] == TOKEN:
        return True
    pa = request.headers.get('Proxy-Authorization', '')
    if pa.startswith('Basic '):
        try:
            u, p = base64.b64decode(pa[6:]).decode().split(':', 1)
            if p == TOKEN:
                return True
        except Exception:
            pass
    return False


def probe():
    return {
        'hostname': socket.gethostname(),
        'kernel': platform.release(),
        'arch': platform.machine(),
        'time': time.strftime('%Y-%m-%d %H:%M:%S %Z'),
        'uid': os.getuid(),
        'whoami': run('id'),
        'cpu_count': os.cpu_count(),
        'meminfo': run('free -m'),
        'net': {
            'ipify_v4': run('curl -4 -sS -m 10 https://api.ipify.org'),
            'trace': run('curl -sS -m 10 https://www.cloudflare.com/cdn-cgi/trace | head -12'),
            'via_warp': run('curl -sS -m 15 --socks5-hostname 127.0.0.1:1080 https://api.ipify.org 2>&1'),
            'warp_trace': run('curl -sS -m 15 --socks5-hostname 127.0.0.1:1080 https://www.cloudflare.com/cdn-cgi/trace 2>&1 | head -12'),
        },
        'tools': {t: shutil.which(t) for t in ['python3','curl','ip','bash']},
        'bin': run('ls -lh /opt/bin/ 2>&1'),
        'daemons': {n: alive(n) for n in ['tailscaled','easytier','usque']},
    }


async def h_health(r):
    return web.Response(text='ok')


async def h_probe(r):
    if not authed(r): return web.Response(status=401, text='unauthorized')
    return web.json_response(probe())


async def h_exec(r):
    if not authed(r): return web.Response(status=401, text='unauthorized')
    q = parse_qs(urlsplit(r.path_qs).query)
    cmd = q.get('cmd', [''])[0]
    if not cmd: return web.json_response({'error': 'missing cmd'}, status=400)
    tmo = int(q.get('timeout', ['25'])[0])
    out = await asyncio.get_event_loop().run_in_executor(None, lambda: run(cmd, tmo))
    return web.json_response({'cmd': cmd, 'out': out})


async def h_ts_up(r):
    if not authed(r): return web.Response(status=401, text='unauthorized')
    res = start('tailscaled', [f'{BIN}/tailscaled','--tun=userspace-networking',
                               f'--state={STATE}/ts.state', f'--socket={STATE}/ts.sock','--port=0'], 'tailscaled')
    await asyncio.sleep(2)
    if res.get('ok'):
        res['up'] = run(f'{BIN}/tailscale --socket={STATE}/ts.sock up --hostname blitz-de --accept-routes --timeout=20s', 45)
    return web.json_response(res)


async def h_ts_status(r):
    if not authed(r): return web.Response(status=401, text='unauthorized')
    return web.json_response({'status': run(f'{BIN}/tailscale --socket={STATE}/ts.sock status 2>&1 | head -20'),
                              'ip': run(f'{BIN}/tailscale --socket={STATE}/ts.sock ip -4 2>&1')})


async def h_et_up(r):
    if not authed(r): return web.Response(status=401, text='unauthorized')
    res = start('easytier', [f'{BIN}/easytier-core','--network-name','oclab',
                             '--network-secret', os.environ.get('ET_SECRET',''),
                             '-p','udp://nl-ams01.altare.global:25433',
                             '--hostname','blitz-de','--no-listener',
                             '--rpc-portal','127.0.0.1:15888'], 'easytier')
    return web.json_response(res)


async def h_et_status(r):
    if not authed(r): return web.Response(status=401, text='unauthorized')
    return web.json_response({'out': run(f'{BIN}/easytier-cli -p 127.0.0.1:15888 peer 2>&1 | head -30'),
                              'log': read(os.path.join(STATE,'easytier.log'), 1500)})


async def h_usque_up(r):
    if not authed(r): return web.Response(status=401, text='unauthorized')
    res = start('usque', [f'{BIN}/usque','socks','--http2','-c',f'{STATE}/usque.json',
                          '-b','127.0.0.1','-p','1080'], 'usque')
    return web.json_response(res)


async def h_logs(r):
    if not authed(r): return web.Response(status=401, text='unauthorized')
    q = parse_qs(urlsplit(r.path_qs).query)
    return web.json_response({'log': read(os.path.join(STATE, q.get('name',['gateway'])[0]+'.log'), 6000),
                              'daemons': {n: alive(n) for n in PROCS}})


# ---------------- WebSocket 隧道 ----------------
async def _ws_tunnel(request, force_via):
    """force_via: None=直连目标；('127.0.0.1',1080)=先链到 usque 再出"""
    if not authed(request):
        return web.Response(status=401, text='unauthorized')
    ws = web.WebSocketResponse(max_msg_size=0)
    await ws.prepare(request)
    writer = None
    try:
        first = await asyncio.wait_for(ws.receive(), timeout=20)
        if first.type != aiohttp.WSMsgType.TEXT:
            await ws.close(); return ws
        target = json.loads(first.data)
        host, port = target.get('host'), int(target.get('port', 443))
        if not host:
            await ws.send_str('ERR: missing host'); await ws.close(); return ws

        try:
            if force_via:
                # 先连本地 SOCKS（usque），再让它在隧道里解析/连接目标
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(force_via[0], force_via[1]), timeout=20)
                # SOCKS5 握手（无认证）
                writer.write(b'\x05\x01\x00'); await writer.drain()
                if (await asyncio.wait_for(reader.readexactly(2), 10))[1] != 0:
                    raise RuntimeError('socks auth failed')
                hb = host.encode()
                writer.write(b'\x05\x01\x00\x03' + bytes([len(hb)]) + hb
                             + struct.pack('!H', port))
                await writer.drain()
                rep = await asyncio.wait_for(reader.readexactly(4), 15)
                if rep[1] != 0:
                    raise RuntimeError('socks connect code=%d' % rep[1])
                atyp = rep[3]
                if atyp == 1:   await reader.readexactly(4)
                elif atyp == 3: await reader.readexactly((await reader.readexactly(1))[0])
                elif atyp == 4: await reader.readexactly(16)
                await reader.readexactly(2)
            else:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(host, port), timeout=20)
        except Exception as e:
            await ws.send_str('ERR: connect %s' % e); await ws.close(); return ws

        await ws.send_str('OK')

        async def ws_to_tcp():
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.BINARY:
                    writer.write(msg.data); await writer.drain()

        async def tcp_to_ws():
            try:
                while True:
                    data = await reader.read(65536)
                    if not data: break
                    await ws.send_bytes(data)
            except Exception:
                pass

        await asyncio.gather(ws_to_tcp(), tcp_to_ws(), return_exceptions=True)
    except Exception as e:
        try: await ws.send_str('ERR: %s' % e)
        except Exception: pass
    finally:
        if writer:
            try: writer.close()
            except Exception: pass
        try: await ws.close()
        except Exception: pass
    return ws


async def h_ws(request):
    return await _ws_tunnel(request, None)


async def h_ws_warp(request):
    """强制经容器内 usque（127.0.0.1:1080）出，支持 IPv6"""
    return await _ws_tunnel(request, ('127.0.0.1', 1080))


async def h_ws_old(request):
    if not authed(request):
        return web.Response(status=401, text='unauthorized')

    ws = web.WebSocketResponse(max_msg_size=0)
    await ws.prepare(request)

    writer = None
    try:
        first = await asyncio.wait_for(ws.receive(), timeout=20)
        if first.type != aiohttp.WSMsgType.TEXT:
            await ws.close(); return ws
        target = json.loads(first.data)
        host, port = target.get('host'), int(target.get('port', 443))
        if not host:
            await ws.send_str('ERR: missing host'); await ws.close(); return ws
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=20)
        except Exception as e:
            await ws.send_str('ERR: connect %s' % e); await ws.close(); return ws
        await ws.send_str('OK')

        async def ws_to_tcp():
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.BINARY:
                    writer.write(msg.data); await writer.drain()

        async def tcp_to_ws():
            try:
                while True:
                    data = await reader.read(65536)
                    if not data: break
                    await ws.send_bytes(data)
            except Exception:
                pass

        await asyncio.gather(ws_to_tcp(), tcp_to_ws(), return_exceptions=True)
    except Exception as e:
        try: await ws.send_str('ERR: %s' % e)
        except Exception: pass
    finally:
        if writer:
            try: writer.close()
            except Exception: pass
        try: await ws.close()
        except Exception: pass
    return ws


def make_app():
    app = web.Application()
    app.router.add_get('/health', h_health)
    app.router.add_get('/probe', h_probe)
    app.router.add_get('/exec', h_exec)
    app.router.add_get('/logs', h_logs)
    app.router.add_post('/ts/up', h_ts_up)
    app.router.add_get('/ts/status', h_ts_status)
    app.router.add_post('/et/up', h_et_up)
    app.router.add_get('/et/status', h_et_status)
    app.router.add_post('/usque/up', h_usque_up)
    app.router.add_get('/ws', h_ws)
    app.router.add_get('/ws-warp', h_ws_warp)
    return app


if __name__ == '__main__':
    port = int(os.environ.get('PORT', '8080'))
    print('gateway(aiohttp) on 0.0.0.0:%d' % port, flush=True)
    web.run_app(make_app(), host='0.0.0.0', port=port, access_log=None)
