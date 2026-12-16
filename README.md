# Identity Portal

统一身份门户为成员提供登录、账号管理与应用授权入口。它通过 OIDC 接入身份服务，通过明确的应用权限控制可见入口。门户管理员与网络管理员具有独立职责。开发与测试使用示例身份和临时数据。

## 本地验证

使用 Python 3.12。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m compileall -q identity deploy tests
```

`tests/runtime-config.json` 是容器启动检查用的测试配置。需要连接自己的身份服务时，按[部署示例](deploy/README.md)准备独立配置。

## 目录

- `identity/` 提供身份接入、权限判断、账号和应用服务。
- `dist/` 与 `templates/` 提供静态资源和页面。
- `tests/` 使用合成数据覆盖身份、权限、网络与恢复行为。
- `deploy/` 提供可按环境填写的部署示例。

项目许可证见 [LICENSE](LICENSE)。自带字体的许可文本在 `dist/fonts/`。
