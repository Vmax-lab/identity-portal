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
- `dist/` 与 `templates/` 提供静态资源和页面。首页还是原来那一套（`templates/dawn.html`、`dist/styles.css`、`dist/dawn.*`、`dist/home.css`、`dist/app.js`、`dist/dawn/`、`dist/places/`、Instrument Sans 字体），只有它在用，首页定稿后一起换掉。
  其余页面是一套：`templates/shell.html`（标志、图标、地球）、`dist/site.css`（颜色、字体、按钮、输入框、面板、⌘K）和 `dist/page.js`（折叠、列表移动、照片入场）。黑底白字，颜色只用来表示状态。画面上的东西要么是真照片、真数据，要么是准确的图。
  站内页用 `templates/inner.html` 和 `dist/inner.css`；登录（`gate.css`）、退出和出错页只有一句话，后面是地球的照片，不登录也能取。照片的编号和出处见 `art/photo/README.md`。`manage.css`、`tail.css` 各管一类页面。
  Tail 页上面的图按真实数据画：横线是控制服务器，每台设备按离线多久往下掉，在线的就在线上；没给时间的写「多久未知」。进 pilipala 的授权页只准载本地样式，`media.css` 自成一份。
  从首页走进 STARGATE 或 Mission 是一次推近（`dist/app.js`）：最后一帧和对方站的第一帧相同，两边的画法要一起改（`dist/home.css` 的 `.orbit`，包括地平线上那道光；`templates/doors.html` 和 `dist/doors.css`）。从这两个站回来（地址带 `?from=amax` 或 `?from=mission`，或按浏览器的后退）时，首页先停在那最后一帧，再倒着退回来，只播一遍；图不在手边就不等，那一帧直接淡出。
- `art/photo/` 是照片的出处和裁剪脚本。`art/dawn/` 是画首页那些图的脚本，网站运行时不需要。改画面后用 `art/dawn/draw.sh` 重画，要装什么写在它开头；中间文件在 `art/dawn/work/`，不进仓库。木屋、银幕和卫星是 `art/dawn/models/` 里的 Blender 模型，天空和大地是 `world.py`、`country.py`。
- 从首页、头像菜单或 ⌘K 进入 pilipala 时，新标签页直接打开网页版。账号页的 pilipala 栏和 ⌘K 的「pilipala 怎么看」提供客户端与登录说明（`/account/media`）。首页留在原处，银幕暗下来，回来再亮（`dist/app.js`）。暗的银幕是另一张图 `dist/dawn/e-off*`，有人伸手去点时才下载。
- 右上角头像的面板（`templates/pass_menu.html`）每页都一样：上面是能进的站，下面是账号；首页、菜单、快捷搜索和账号页的服务列表都按身份显示。每个站有自己的标志（`templates/shell.html` 的 `glyph`），账号页和 ⌘K 用的是同一组；首页暂时还用 `dist/places/` 里的小图。
- 已实名、启用的成员可见 STARGATE 和 Mission。所有者和站务管理员可用 pilipala。所有者和网络管理员可见 Tail 入口并签发接入码。成员可直接访问 `/network` 查看个人和共用设备。详见[设备页和入口](docs/tail-labels-contract.md)及[媒体同步](deploy/README.md#媒体执行确认)。
- `tests/` 使用合成数据覆盖身份、权限、网络与恢复行为。
- `deploy/` 包含[部署入口](deploy/README.md)、身份服务、[运维工具](deploy/ops/README.md)与[发布步骤](deploy/RELEASING.md)。镜像、策略与部署文件取自同一个通过检查的提交。

项目许可证见 [LICENSE](LICENSE)。自带字体的许可文本在 `dist/fonts/`。
