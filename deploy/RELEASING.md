# 发布与回退

## 打包

1. 等待 `main` 上目标提交的推送检查成功。在 Actions 的 `identity-ci` 选择 `main` 手动运行，填入完整的 40 位提交号。留空只导出固定版本的基础镜像，保留一天。
2. `package` 校验目标属于 `origin/main`，核对本仓库该次推送和同次尝试的 `test-and-build` 均成功。镜像、部署文件和策略从该提交导出。产物 `portal-<提交号>` 保留三天。检查不可用时停止，稍后重试。没有自动部署。
3. 本地复核可在拥有完整历史并已同步 `origin/main` 的仓库根目录运行以下命令。需要 Python 3.12、Git、Docker 和公开 CI 读取权限。输出目录须尚不存在。

```sh
python3.12 deploy/package.py --sha "$SHA" --output "$OUTPUT"
```

## 验收与切换

- 确认 `revision`、`deploy-revision`、`source.json` 的 `sha` 均等于目标提交。核对 `ci_run_id`、`image.tar.gz` 的 `archive_sha256`。加载镜像后核对 `portal-<提交号>` 产物中镜像 `portal:<提交号>` 的 ID 与 `image_sha256` 一致。
- 将 `deploy/` 和 `identity/policy.py` 按原相对路径放到新的版本目录。按[配置说明](CONFIGURATION.md)提供运行参数。包内不含本地配置样例 JSON。保留上个版本目录、镜像和相容配置，验证备份可恢复。
- 核对实际挂载及镜像，先验证身份服务、投影发布和共享策略，再验证门户健康检查、登录退出、权限与[媒体执行确认](README.md#媒体执行确认)。验证后记录当前版本。服务重建后仍应使用同版挂载和镜像。
- 登录样式或注册表单变更时，按 [branding.py](authentik/branding.py) 或 [enrollment.py](authentik/enrollment.py) 文件头的步骤单独同步。恢复流程变更前核对原阶段绑定，按 [recovery_migration.py](authentik/recovery_migration.py) 进行迁移并用合成账号复核旧链接。

## 回退

暂停受影响入口。一起恢复上个可用镜像、配置、策略与部署目录，重建受影响的容器并重复验收。已写入身份服务的样式、表单和流程须单独复核。数据库变更先判断兼容性和新增写入，保留当前数据，禁止直接用旧快照覆盖。
