# blitz-probe

环境能力探测服务。部署后访问根路径返回 JSON 报告：

- 系统/内核/发行版
- CPU 核数与型号、负载
- 内存限额（cgroup）
- 磁盘与可写目录
- 网络接口、路由、DNS、出站连通性
- 已安装工具链
- 进程列表、挂载点
- 权限（CapEff / Seccomp / NoNewPrivs）
- 能否 fork / 绑定端口

`/health` 返回 `ok`。
