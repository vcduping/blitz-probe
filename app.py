#!/usr/bin/env python3
"""blitz.cloud 能力探测服务"""
import json, os, platform, socket, subprocess, sys, time, shutil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def run(cmd, timeout=8):
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return (r.stdout or r.stderr or '').strip()[:4000]
    except Exception as e:
        return 'ERR: %s' % e


def read(path, limit=4000):
    try:
        with open(path, 'r', errors='ignore') as f:
            return f.read()[:limit].strip()
    except Exception as e:
        return 'ERR: %s' % e


def probe():
    d = {}
    # 系统
    d['hostname'] = socket.gethostname()
    d['uname'] = ' '.join(platform.uname())
    d['distro'] = read('/etc/os-release')
    d['kernel'] = platform.release()
    d['python'] = sys.version
    d['arch'] = platform.machine()
    d['time'] = time.strftime('%Y-%m-%d %H:%M:%S %Z')
    d['uptime'] = read('/proc/uptime')

    # 身份与权限
    d['uid'] = os.getuid()
    d['gid'] = os.getgid()
    d['whoami'] = run('id')
    d['proc_status_cap'] = [l for l in read('/proc/self/status').split('\n')
                            if l.startswith(('Cap', 'Seccomp', 'NoNewPrivs'))]
    d['env'] = {k: (v[:120] + '...' if len(v) > 120 else v)
                for k, v in sorted(os.environ.items()) if 'TOKEN' not in k.upper() and 'SECRET' not in k.upper() and 'PASS' not in k.upper()}

    # CPU
    d['cpu_count'] = os.cpu_count()
    d['cpuinfo_model'] = run("grep -m1 'model name' /proc/cpuinfo | cut -d: -f2")
    d['loadavg'] = read('/proc/loadavg')

    # 内存
    d['meminfo'] = run('free -m')
    d['cgroup_mem'] = read('/sys/fs/cgroup/memory.max') or read('/sys/fs/cgroup/memory/memory.limit_in_bytes')

    # 磁盘
    d['df'] = run('df -h')
    d['writable'] = {p: os.access(p, os.W_OK) for p in ['/tmp', '/app', '/home', '/var/tmp', '/']}

    # 网络
    d['interfaces'] = run("ip -4 addr show 2>/dev/null || ifconfig -a 2>/dev/null")
    d['routes'] = run('ip route 2>/dev/null')
    d['resolv'] = read('/etc/resolv.conf')
    d['dns_test'] = run('getent hosts example.com 2>/dev/null || nslookup example.com 2>/dev/null')
    d['outbound'] = {
        'http_ipify': run('curl -sS -m 8 https://api.ipify.org 2>/dev/null || echo NO_CURL'),
        'https_google': run('curl -sS -m 8 -o /dev/null -w "%{http_code}" https://www.google.com 2>/dev/null || echo NO_CURL'),
        'tcp_1.1.1.1:443': run('timeout 5 bash -c "exec 3<>/dev/tcp/1.1.1.1/443 && echo OK" 2>/dev/null || echo FAIL'),
        'tcp_8.8.8.8:53': run('timeout 5 bash -c "exec 3<>/dev/tcp/8.8.8.8/53 && echo OK" 2>/dev/null || echo FAIL'),
        'tcp_github:22': run('timeout 5 bash -c "exec 3<>/dev/tcp/github.com/22 && echo OK" 2>/dev/null || echo FAIL'),
    }
    d['listening'] = run('ss -tlnp 2>/dev/null || netstat -tlnp 2>/dev/null')

    # 工具
    d['tools'] = {t: shutil.which(t) for t in
                  ['python3', 'node', 'npm', 'go', 'java', 'php', 'git', 'curl', 'wget',
                   'ssh', 'sshd', 'nc', 'ncat', 'socat', 'docker', 'gcc', 'make', 'perl', 'bash', 'sh']}

    # 进程
    d['processes'] = run('ps aux 2>/dev/null | head -25')

    # 挂载
    d['mounts'] = run("mount | grep -vE 'proc|sysfs|cgroup|devpts|mqueue|shm' | head -20")

    # 能力测试
    d['can_fork'] = run('bash -c "echo fork-ok" 2>&1')
    d['can_bind'] = None
    try:
        s = socket.socket()
        s.bind(('0.0.0.0', 0))
        port = s.getsockname()[1]
        s.close()
        d['can_bind'] = 'OK port=%d' % port
    except Exception as e:
        d['can_bind'] = 'ERR %s' % e

    return d


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/health':
            body = b'ok'
            self.send_response(200)
        else:
            body = json.dumps(probe(), ensure_ascii=False, indent=2).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


if __name__ == '__main__':
    port = int(os.environ.get('PORT', '8080'))
    print('probe on 0.0.0.0:%d' % port, flush=True)
    ThreadingHTTPServer(('0.0.0.0', port), H).serve_forever()
