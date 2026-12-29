# 分来源备份

命令形式为 `python3 -IB offsite.py --source <来源> <操作>`。默认来源为 `identity`。其他来源各自使用同名环境文件、独立每日心跳和保留设置。核对安装路径及恢复范围后，才可将 `SOURCE_JSON` 的 `confirmed` 设为 `true`。逐项试送、列举快照、验证回读和[隔离恢复](RESTORE.md)。

- [control](control.env.example) 在受限暂存目录收集控制面 SQLite 快照、配置、配套密钥和代理材料。核对内嵌或外部中继配置、额外依赖和剩余空间。禁止在演练中启动第二个在线控制面。
- [compute](compute.env.example) 从[计算备份](../compute-backup/README.md)选择最新完整集，核对共享锁、时间格式、成功标记与摘要。
- 独立团队站和预览站用 `team-NN`、`preview-NN`，其中 NN 为两位编号。逐项约定生产者的时区、锁或不可变目录、必需与可选文件、成功依据和 SQLite 清单。不接收活动数据库旁的日志文件。

每次只处理一个来源。单元模板为 [portal-offsite@.service](portal-offsite@.service)。使用前检查调度与生产者的先后关系，失败时先排查最新集，禁止静默改用旧集。
