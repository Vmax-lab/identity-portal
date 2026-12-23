# J4RV1S 主站

J4RV1S 主站（Identity Portal）是团队的统一身份门户，为成员提供登录、账号管理与应用授权入口。它通过 OIDC 接入身份服务，通过明确的应用权限控制可见入口。站务管理员与网络管理员具有独立职责。开发与测试使用示例身份和临时数据。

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
- `dist/` 与 `templates/` 提供静态资源和页面。首页和登录前的入口是同一个清晨：一道地平线，光弧升空是 STARGATE，雾里的山是 Mission，有灯的海是 Tail；一个人能进哪几个，画面就由哪几处景组成（`templates/dawn.html`、`dist/dawn.css`、`dist/dawn.js`）。
  站内页面（目前是账号页，`templates/inner.html`、`dist/inner.css`）上面是同一道地平线裁成的一条（`dist/strips/`），下面是带分隔线的列表，不用卡片。
  其余页面暂时还是旧的墙面和洞口，颜色随早、中、傍晚、夜里变（`data-time`）。
  `dist/styles.css` 是公共部分，`home.css`、`gate.css`、`account.css`、`tail.css` 各管一类页面。
- `art/dawn/` 是画这些景的脚本，网站运行时不需要。改画面后重跑：`python3 -m venv 目录 && 目录/bin/pip install numpy scipy numba pillow && 目录/bin/python art/dawn/scene.py [场景名…]`，结果写进 `dist/dawn/`（每层一份 AVIF，另一份 WebP 给不认 AVIF 的旧内核），并重裁 `dist/places/` 和 `dist/strips/`；只重裁用 `--places`。场景名是 `s`、`m`、`t` 的组合，手机竖版加 `-tall`。
- 右上角头像的面板（`templates/pass_menu.html`）每页都一样：上面是每个站的一扇窗，下面是账号；没有权限的平台不出现，原因只在账号页写。窗里的小图在 `dist/places/`，是从首页那张画里裁的。
- 还没改版的内页，左上角仍是 `templates/site_nav.html`。
- `tests/` 使用合成数据覆盖身份、权限、网络与恢复行为。
- `deploy/` 提供可按环境填写的部署示例。

项目许可证见 [LICENSE](LICENSE)。自带字体的许可文本在 `dist/fonts/`。
