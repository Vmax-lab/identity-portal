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

## 发布和回退

以通过 main 检查的完整提交构建镜像，记录提交、制品和校验结果。发布者在自己的部署环境提供配置和数据，验收健康状态、登录和受影响的功能，确认后更新发布记录。回退使用上一个成功镜像和相容配置。涉及数据变更时先确认迁移与恢复方案。

`authentik-policies.example.py` 展示注册和密码恢复的通用表达式，`authentik-recovery.example.py` 使用示例流程和阶段名，`legacy-freeze.example.py` 接收操作员提供的显式输入路径。先用临时数据验证，再按环境决定是否采用这些示例。
