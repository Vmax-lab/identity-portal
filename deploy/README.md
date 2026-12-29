# 部署示例

## 本地镜像

```sh
docker build --tag identity-portal:local .
```

复制 `portal.config.example.json` 到自己的配置目录。替换示例域名、身份服务客户端、认证凭据和数据库配置。创建数据目录并给容器的非 root 用户写权限。配置文件与实际凭据由部署者通过受控渠道提供。

```sh
export PORTAL_IMAGE=identity-portal:local
export PORTAL_CONFIG_FILE="$PWD/portal.local.json"
export PORTAL_DATA_DIR="$PWD/portal-data"
docker compose -f deploy/portal.compose.example.yaml up -d
```

示例端口只绑定本机。需要外部访问时，由部署者为正式域名设置 HTTPS、回调地址和反向代理，核对登录、退出、普通成员访问和管理员权限。

## 网页登录与分批切换

主站私库 `database` 与账号投影库 `projection` 使用不同的本地 SQLite 文件。先用同版的账号投影进程 `python -m identity.worker` 读取 `PORTAL_CONFIG`，确认它已建表并成功采集，再启动门户。上面的单容器示例只启动门户。各进程都要能读写同一个投影库及其 WAL 文件。新网页登录需要提供方签发的 `sid` 和整数秒 `auth_time`，缺少声明或无法确认共享关联时拒绝登录。命令行凭据不写网页登录关联。

`one_sign_out` 只用于分批发布，默认关闭。先让三个站都记录关联并执行结束检查，分别验证旧会话只退本站。三个提供方绑定同一个允许匿名进入的退出流程，依次结束统一登录、跳到主站固定的 `/signed-out`。用合成账号确认仅带 `client_id` 的退出请求能回到结果页，再将三站开关设为布尔值 `true`。稳定后移除开关，保留旧会话的范围判断。

只结束这一次网页登录。切换账号时结束本站之前关联的那一次登录。已结束的标识摘要自最后一次命中保留 30 天加 60 秒时差。新建网页会话时，距统一登录认证满 30 天或命中已结束记录，最多要求重新验证一次。其他设备、命令行和任务不受影响。回退先关闭开关，保留共享表、结束检查与清理。不要把旧会话快照覆盖到现役库上。

## 发布和回退

以通过 main 检查的完整提交构建镜像，记录提交、制品和校验结果。发布者在自己的部署环境提供配置和数据，验收健康状态、登录和受影响的功能，确认后更新发布记录。回退使用上一个成功镜像和相容配置。涉及数据变更时先确认迁移与恢复方案。

`authentik-policies.example.py` 展示注册和密码恢复的通用表达式，`authentik-recovery.example.py` 使用示例流程和阶段名，`legacy-freeze.example.py` 接收操作员提供的显式输入路径。先用临时数据验证，再按环境决定是否采用这些示例。

## 媒体执行确认

统一账号的观看资格仍由所有者或站务管理员身份、启用状态和实名决定。独立管理员 `legacy_media` 不参与同步。撤权会停用已关联的普通账号，保留账号和观看记录。恢复资格时复用同一 ID。已签发的播放直链可能存续到自身过期。

### Jellyfin 并排验证

1. 使用 Jellyfin 12.4 和[官方 LDAP 插件 v24](https://github.com/jellyfin/jellyfin-plugin-ldapauth/blob/v24/LDAP-Auth/LDAPAuthenticationProviderPlugin.cs#L103-L137)。关闭 `CreateUsersFromLdap` 和 `AllowPassChange`，将 `LdapAdminFilter` 设成 `_disabled_`。LDAP 搜索只允许经过同一门户授权策略的人，搜索和登录名属性须与门户用户名一致，UID 用稳定唯一值。保留独立本地管理员。
2. 用同版门户镜像、宿主网络、非 root 和只读根运行一份 `python -m identity.media_worker`。仅独立的 `/data` 可写。环境变量 `MEDIA_CONFIG` 指向仓库外、只允许执行器读的 JSON。填 `portal_url`、`agent_token`、`jellyfin_key`、`excluded_ids`（独立管理员等排除账号的 32 位小写十六进制 ID）、`state`（新文件，如 `/data/jellyfin.json`）及 `ldap_expected`。后者逐项核实插件配置，至少给出 `LdapServer`、`LdapBaseDn`、`LdapSearchFilter`、`LdapUidAttribute`、`LdapUsernameAttribute`、`LdapSearchAttributes`。绑定口令只交给 LDAP 插件。执行器只对回环地址 `127.0.0.1:8097` 使用管理密钥，旧鉴权保持关闭。
3. 新库从空映射启动。不得套用旧状态或按重名接管。切换前暂停媒体入口及旧执行器，保全旧映射和目录记录。若门户仍有旧库的非空外部 ID，先逐人核验并由维护者另行处理，执行器不会覆盖它。新旧执行器不能同时回报。用合成成员确认首次登录、续期、撤权和其他用户不受影响，再开放入口。回退时先停新执行器、保持入口关闭，恢复旧镜像、配置和配套映射，核对目录版本并等旧执行器重新确认。观看记录另行迁移。

[建户接口](https://github.com/jellyfin/jellyfin/blob/v12.4/Jellyfin.Api/Controllers/UserController.cs#L520-L532)只接受名字和密码。执行器先记待核状态，用随机临时名和随机强密码建本地账号，刚创建时可能短暂启用。拿到新 ID 后立即写入停用的 LDAP 观看策略，回读一致才改为正式名，再次核实仍停用后才启用。最后核对权限与 ID，先保存已核实的映射，再回报门户。首次回报被拒或断线时先停用，下轮按门户最新资格复用同一 ID。观看策略允许所有片库和播放，不限制登录会话数，禁止管理、分享、删除、下载、转码、重封装和控制别人的设备。

遇到同名、权限漂移或创建回包丢失，检查执行器警告及 `pending`。创建中断不会自动再开户。维护者暂停执行器，对照 Jellyfin 建户时间和已确认的 ID，核对并停用残留的 `setup-` 随机名账号。不能仅凭名字前缀修改账号。人工核清归属、权限和门户对应关系后再处理待核项。密钥、配置响应、随机名和密码不要写入日志。单人写入明确被拒不续期，其他人继续。目录、策略、限流或网络故障中止该轮，能访问媒体服务时按末次成功的租期逐个停用。媒体服务本身不可达时需恢复通信后复核。

### 门户确认与续期

门户、账号投影进程和独立读取策略的进程同步更新 `identity/policy.py`。新版本首次生效及站务管理员任免后，都要等执行器回报新版本。旧的个人授权不会改变资格或续期结果。

旧 Emby 授权可单独清理。先在配置了 `PORTAL_CONFIG` 的门户环境运行 `python -m identity.clean_media_grants`，默认只读并显示数量。要清理时追加 `--apply`。只移除非独立账号的 `attributes.portal.grants.media`，保留角色、同步记录、账号映射及其他服务数据。清理不影响切换生效。不要重跑历史的 `opt_in_migration`。

启用需要执行确认的媒体服务时，给门户挂载独立临时目录，默认容器路径为 `/run/portal-media-leases`，也可通过 `MEDIA_LEASE_DIR` 设置绝对路径。只有门户能写。账号投影进程和所有独立加载策略的进程须使用同版策略，只读挂载同一目录。以相同用户读取时目录权限 0700。跨用户时使用专用只读组，目录 2750，文件 0640。挂载目录以支持同目录原子替换，不要挂载单个文件。将临时目录排除在备份和恢复之外。

先准备空目录和所有读取端，再切换写入端。目录中的媒体确认状态只在授权版本、执行结果或映射变化时更新。每次有效确认刷新独立的 90 秒时限。没有可用确认文件、内容或时钟异常、映射不匹配都拒绝使用，旧目录时间戳不作为后备。冷启动时先等执行器回报。用合成成员验证首次回报、连续续期、停止续期后拒绝和撤权。切换失败时保持媒体入口暂停，同步回退读写端并重新确认后再开放。
