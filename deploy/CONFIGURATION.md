# 配置与挂载

## 门户

将 [portal.config.example.json](portal.config.example.json) 复制到仓库外的受限目录。替换所有示例值。用 HTTPS 根地址填写 `origin`、`identity_url`，末尾不带斜杠。登记严格匹配的 `/auth/callback` 回调。分别生成会话密钥、目录访问凭据和客户端密钥。容器内由 `PORTAL_CONFIG` 指向只读配置。

按顺序叠加 [身份服务](authentik/compose.yaml) 和 [门户](portal.compose.yaml)。相对挂载以第一份 Compose 文件为基准。保持包内目录不变。核对下列输入。

| 输入 | 用途 |
| --- | --- |
| `PG_PASS`、`AUTHENTIK_SECRET_KEY`、`AUTHENTIK_BOOTSTRAP_TOKEN`、`AUTHENTIK_BOOTSTRAP_PASSWORD_HASH` | 由运行环境提供，禁止提交或写到日志 |
| `IDENTITY_DATA_DIR`、`LDAP_CLI_ENV` | 持久化身份数据与独立目录桥配置 |
| `PROXY_NETWORK` | 已存在的反向代理网络 |
| `PORTAL_IMAGE`、`PORTAL_CONFIG_FILE` | 本次镜像标签与只读配置文件的绝对路径 |
| `PORTAL_DATA_DIR`、`PROJECTION_DIR` | 门户业务库在 `/data`，共享投影库在 `/accounts`。相应进程须能写库及 WAL |

容器的门户用户为 `10002:20001`。先验证目录权限。需要[媒体执行确认](README.md#媒体执行确认)时最后叠加 `ops/media-leases.compose.yaml`，提供 `PORTAL_LEASE_DIR`、`PORTAL_LEASE_GID` 和本版 `identity/policy.py` 的绝对路径 `PORTAL_POLICY_FILE`。

## 身份服务

初始化前备份原库，核对数据库迁移结果和默认蓝图。按 [bootstrap.py](authentik/bootstrap.py) 准备独立的受限 JSON，登记应用、邀请配置、各客户端与目录访问凭据。将 `PORTAL_BOOTSTRAP_CONFIG` 指向容器内该文件。先按脚本头部说明放好恢复迁移脚本，再在对应版本的 `ak shell` 初始化。

导入历史账号前核对所有者映射。只在迁移窗口使用 [freeze_legacy.py](freeze_legacy.py) 冻结旧身份写入并生成独立快照。启用新目录后禁止重新开放旧密码源。管理员变更前保留可用的管理入口，用普通账号和管理员账号分别验证权限。
