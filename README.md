# J4RV1S 主站

J4RV1S 主站（Identity Portal）是团队的统一身份门户，为成员提供登录、账号管理与应用授权入口。它通过 OIDC 接入身份服务，通过明确的应用权限控制可见入口。站务管理员与网络管理员具有独立职责。开发与测试使用示例身份和临时数据。

## 本地验证

使用 Python 3.12。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m unittest discover -s deploy/ops -v
.venv/bin/python -m compileall -q identity deploy tests
```

`tests/runtime-config.json` 是容器启动检查用的测试配置。需要连接自己的身份服务时，按[配置说明](deploy/CONFIGURATION.md)准备独立配置。

## 目录

- `identity/` 提供身份接入、权限判断、账号和应用服务。
- `dist/` 与 `templates/` 提供静态资源和页面。所有页面是同一个清晨的世界：行星边缘上升起的尾迹是 STARGATE，挂着绳结的木屋是 Mission，天上的卫星是 Tail，露天银幕是 pilipala；一个人能进哪几个，首页就有哪几样（`templates/dawn.html`、`dist/dawn.css`、`dist/dawn.js`、`dist/home.css`）。世界本身是一张图，每样东西各是一层，图在 `dist/dawn/`。
  站内页面都用 `templates/inner.html` 和 `dist/inner.css`：上面是同一个世界裁成的一条（`dist/dawn/strip.*`，每页同一张，切页不重新下载），下面是带分隔线的列表，不用卡片。Tail 页上每台设备是地上的一盏灯，连着的才亮，并有一道光接到卫星。出错页和退出页也用它，所以 `inner.css`、`dawn.js` 和这一条图不登录也能取。
  `dist/styles.css` 是公共部分（字体、按钮、面板、⌘K），颜色在 `dist/dawn.css`；`home.css`、`gate.css`、`manage.css`、`tail.css` 各管一类页面。
  从首页走进 STARGATE 或 Mission 是一次推近（`dist/app.js`）：最后一帧和对方站的第一帧相同，两边的画法要一起改（`dist/home.css` 的 `.orbit`，包括地平线上那道光；`templates/doors.html` 和 `dist/doors.css`）。从这两个站回来（地址带 `?from=amax` 或 `?from=mission`，或按浏览器的后退）时，首页先停在那最后一帧，再倒着退回来，只播一遍；图不在手边就不等，那一帧直接淡出。
- `art/dawn/` 是画这些图的脚本，网站运行时不需要。改画面后用 `art/dawn/draw.sh` 重画，要装什么写在它开头；中间文件在 `art/dawn/work/`，不进仓库。木屋、银幕和卫星是 `art/dawn/models/` 里的 Blender 模型，天空和大地是 `world.py`、`country.py`。
- 从首页、头像菜单或 ⌘K 进入 pilipala 时，新标签页直接打开网页版。账号页的 pilipala 栏和 ⌘K 的「pilipala 怎么看」提供客户端与登录说明（`/account/media`）。首页留在原处，银幕暗下来，回来再亮（`dist/app.js`）。暗的银幕是另一张图 `dist/dawn/e-off*`，有人伸手去点时才下载。
- 右上角头像的面板（`templates/pass_menu.html`）每页都一样：上面是每个站的一扇窗，下面是账号；首页、菜单、快捷搜索和账号页的服务列表都按身份显示。窗里的小图在 `dist/places/`，账号页和 ⌘K 用的是同一组。
- 已实名、启用的成员可见 STARGATE 和 Mission。所有者和站务管理员可用 pilipala。所有者和网络管理员可见 Tail 入口并签发接入码。成员可直接访问 `/network` 查看个人和共用设备。详见[设备页和入口](docs/tail-labels-contract.md)及[媒体同步](deploy/README.md#媒体执行确认)。
- `tests/` 使用合成数据覆盖身份、权限、网络与恢复行为。
- `deploy/` 包含[部署入口](deploy/README.md)、身份服务、[运维工具](deploy/ops/README.md)与[发布步骤](deploy/RELEASING.md)。镜像、策略与部署文件取自同一个通过检查的提交。

项目许可证见 [LICENSE](LICENSE)。自带字体的许可文本在 `dist/fonts/`。
