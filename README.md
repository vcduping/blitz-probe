# blitz-gateway

blitz.cloud 上运行的网关，提供：

- **Token 认证** 的所有接口（`GATEWAY_TOKEN` 环境变量）
- **HTTP CONNECT 代理**（给 sing-box 用，走 443 + TLS）
- **tailscale / easytier / usque** 生命周期管理
- **系统探针**（`/probe`）

## 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 存活检查（免认证）|
| GET | `/probe` | 系统能力探测 |
| GET | `/exec?cmd=...` | 执行命令 |
| GET | `/ts/status` | Tailscale 状态 |
| POST | `/ts/up` | 启动 Tailscale（userspace）|
| POST | `/ts/down` | 停止 |
| GET | `/et/status` | EasyTier 邻居 |
| POST | `/et/up` | 启动 EasyTier |
| POST | `/usque/up` | 启动 usque SOCKS |
| GET | `/logs?name=...` | 读日志 |

## 认证

三种任选：

```bash
# Bearer
curl -H "Authorization: Bearer $TOKEN" https://HOST/probe

# URL 参数
curl "https://HOST/probe?token=$TOKEN"

# CONNECT 代理（Proxy-Authorization）
curl -x https://HOST:443 --proxy-user ":TOKEN" https://example.com
```

## 环境变量

| 变量 | 必需 | 说明 |
|---|---|---|
| `GATEWAY_TOKEN` | ✅ | 认证 token |
| `ET_SECRET` | | EasyTier 网络密码 |
| `PORT` | | 监听端口，默认 8080 |

## 部署

blitz.cloud → New app → Git → 粘贴本仓库地址 → Put it online。
构建时用仓库里的 Dockerfile。
