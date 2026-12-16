#!/bin/bash
# 容器启动时的状态还原 + 服务拉起
# 所有持久化状态通过环境变量（base64）注入，避免 /app/state 被清空后丢失
set -uo pipefail

STATE=/app/state
BIN=/opt/bin
mkdir -p "$STATE" /root/.ssh
chmod 700 /root/.ssh

log() { echo "[bootstrap] $*"; }

# ---------- 1) 还原 usque 配置 ----------
if [ -n "${USQUE_CFG_B64:-}" ] && [ ! -f "$STATE/usque.json" ]; then
  echo "$USQUE_CFG_B64" | base64 -d > "$STATE/usque.json"
  chmod 600 "$STATE/usque.json"
  log "usque.json 已还原"
fi

# ---------- 2) 还原 tailscale 状态 ----------
if [ -n "${TS_STATE_B64:-}" ] && [ ! -f "$STATE/ts.state" ]; then
  echo "$TS_STATE_B64" | base64 -d > "$STATE/ts.state"
  chmod 600 "$STATE/ts.state"
  log "ts.state 已还原"
fi

# ---------- 3) 还原 SSH authorized_keys ----------
if [ -n "${SSH_AUTH_KEYS_B64:-}" ]; then
  echo "$SSH_AUTH_KEYS_B64" | base64 -d > /root/.ssh/authorized_keys
  chmod 600 /root/.ssh/authorized_keys
  log "authorized_keys 已还原"
fi

if [ -f /root/.ssh/authorized_keys ] && [ -s /root/.ssh/authorized_keys ]; then
  mkdir -p /run/sshd
  # 主机密钥：没有就生成（持久化可选）
  [ -f /etc/ssh/ssh_host_ed25519_key ] || ssh-keygen -A >/dev/null 2>&1
  /usr/sbin/sshd -p 22 -o PermitRootLogin=prohibit-password -o PasswordAuthentication=no 2>/dev/null \
    && log "sshd 已启动 :22" || log "sshd 启动失败"
fi

# ---------- 4) Tailscale ----------
"$BIN/tailscaled" --tun=userspace-networking \
  --state="$STATE/ts.state" --socket="$STATE/ts.sock" --port=0 \
  > "$STATE/tailscaled.log" 2>&1 &
sleep 3

TS="$BIN/tailscale --socket=$STATE/ts.sock"
# 优先用已保存的 state（身份稳定，不产生新设备）；
# state 不存在时才用 authkey 注册新身份。
if [ -f "$STATE/ts.state" ] && [ -s "$STATE/ts.state" ]; then
  $TS up --hostname=blitz-de --accept-routes --timeout=20s > "$STATE/ts-up.log" 2>&1 \
    && log "tailscale 用已存 state 恢复身份" || log "tailscale state 恢复失败，回退 authkey"
else
  if [ -n "${TS_AUTHKEY:-}" ]; then
    $TS up --authkey="$TS_AUTHKEY" --hostname=blitz-de --accept-routes --timeout=25s > "$STATE/ts-up.log" 2>&1 \
      && log "tailscale 用 authkey 入网成功" || log "tailscale authkey 失败，见 ts-up.log"
  else
    $TS up --hostname=blitz-de --accept-routes --timeout=15s > "$STATE/ts-up.log" 2>&1 \
      && log "tailscale 入网成功" || log "tailscale 需要授权：$(grep -o 'https://login.tailscale.com/a/[a-z0-9]*' "$STATE/ts-up.log" | head -1)"
  fi
fi

# 暴露 SSH 到 tailnet
sleep 2
$TS serve --bg --tcp=22 tcp://127.0.0.1:22 > /dev/null 2>&1 && log "tailscale serve :22 已配置"

# ---------- 5) usque（可选） ----------
if [ -f "$STATE/usque.json" ] && [ "${USQUE_AUTOSTART:-1}" = "1" ]; then
  setsid "$BIN/usque" socks --http2 -c "$STATE/usque.json" \
    -b 127.0.0.1 -p 1080 > "$STATE/usque.log" 2>&1 &
  log "usque 已启动"
fi

log "bootstrap 完成"
# 保持前台
exec "$@"
