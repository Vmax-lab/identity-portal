# 自检与备份

这些工具由运维逐项安装。打包不启用定时器。复用前核对脚本里的目录、容器服务名、站点域名和依赖，按各单元的 `ExecStart` 放置同版文件。

- [alerts.py](alerts.py) 检查磁盘、身份备份、账号投影、容器和本机 HTTPS 入口。回环探测保留证书验证，不能替代外部可达性验证。
- 按 [alerts.env.example](alerts.env.example) 在受限目录单独配置心跳和通知。核对 [服务](portal-alerts.service) 的环境文件、状态目录和权限。用模拟故障验证抑制重复、升级、提醒与恢复。确认后才启用[定时器](portal-alerts.timer)。停用时同步处理心跳，保留状态。
- [身份备份](../backup_identity.py) 收集目录库、门户业务库和配套配置。启用可选媒体备份前核实采集边界。产物含敏感数据，限制访问，定期做[隔离恢复](offsite/RESTORE.md)。
- 另见[身份日志保留](authentik-retention.md)、[计算备份](compute-backup/README.md)、[异地副本](offsite/README.md)与[容量盘点](capacity/README.md)。
