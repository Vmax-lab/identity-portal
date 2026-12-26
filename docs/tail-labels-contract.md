# Tail 页面接入约定 · v3

适用主站 Flask 模板。所有例子均为虚构。**标签会改变实际互访权限。** 页面只选成员和是否共用，不接收用户填写的 Headscale 标签。

## 页面与入口

| GET | 页面变量与用途 |
| --- | --- |
| `/network` | 已实名的有效成员都可看。个人设备放 `nodes`，共用设备另放 `lab_nodes`。有个人待用码时显示撤销操作。仅网络管理员能看到签发按钮，其他人看到 `network_contacts` 中的管理员姓名。 |
| `/manage/network` | 仅网络管理员。全部设备放 `nodes`，共用设备只出现一次。`manager=true`，可改标签。 |
| `/manage/network/new` | 管理员签发。将原来的设备组、权限复选框换成成员选择和 lab 开关。 |
| `/network/new` | 网络管理员跳转到 `/manage/network/new`。其他成员返回 403。 |

沿用 `network_path`、`manager`、`keys`、`csrf`、`server_url` 和原返回参数。个人页即使由管理员打开，也只按个人范围渲染。空态分清「还没有个人设备」和「网络服务暂时不可用」。成员页提示「要添加设备，找网络管理员要接入码」。列表取不到时 HTTP 503，首页 `GET /api/network/summary` 的 `online`、`total` 可以是 null，不能显示成 0。统计仅含本人的未过期、非 lab 设备。

首页、菜单、快捷搜索和账号页的服务列表都按当前身份过滤。实名且启用的成员可见 STARGATE 和 Mission。所有者及站务管理员可见 Emby。所有者及网络管理员可见 Tail。STARGATE 管理员同时拥有网络管理权限。

`/api/me` 的 `apps` 已按身份过滤。`user.network_viewer` 表示可直接访问个人设备页。`user.network_manager` 控制 Tail 入口和管理操作。缺少管理身份但有个人设备的成员，在账号页个人资料下另有「我的设备」链接。只有共用设备或待用码时不显示。

## 字段

- `nodes` 保留 `id`、`label`、`ipv4`、`ipv6`、`state`（`on/off/exp`）、`expires`、`seen`、`labels` 等。把编号当字符串，地址可能为空。新字段 `lab` 是布尔值，`unassigned` 为真时提示「还没设是谁的，暂时连不上」。不要用原生用户编号 `ownerId` 选择成员。
- 管理页节点用 `member_id` 预选归属，null 表示没有可选归属。`ownerName` 是展示文字。管理员页和管理员签发页都有 `label_members`，每项含 `id`（稳定身份编号）、`name`、`username`、`owner`（布尔）。下拉框展示姓名和用户名，提交 id。若已有编号不在候选中，提示重新选择，不能默选第一人。
- `protected=true` 表示基础设施，隐藏归属选择器，传 `member_id=`，仅切换 lab。后端保留原有基础设施和所有者标签。管理员列表可继续改名、撤销、删除。若 `labels_available=false`，暂停修改归属和签发，提示「暂时读不到设备归属，请稍后再试」。不把读取故障说成未设置。
- `nodes[].owner_missing` 是布尔值。设备有明确的个人或所有者标签，但在可选成员中找不到唯一对应成员时为 true，含同时共用的设备。管理页用 `manager and labels_available and node.owner_missing` 提示重新选择。未分配、仅 lab、受保护的基础设施和归属读取失败时为 false。保留 `ownerName` 供显示。
- `keys[].lab` 是布尔值。待用接入码带 lab 权限时为 true，含同时指定成员的码。直接用 `key.lab` 判断共用，保留 `labels` 供显示。
- `lab_nodes` 每项严格限于 `label`、`ipv4`、`ipv6`、`state`。只显示名称、Tail 地址和状态，不放操作按钮，不与 `nodes` 合并。同一设备兼有个人和 lab 时，个人页只展示在这里。

```json
{
  "label_members": [{"id":"sample-7","name":"示例成员","username":"member7","owner":false}],
  "nodes": [{"id":"701","label":"sample-tablet","ipv4":"192.0.2.7","ipv6":null,"state":"on","member_id":"sample-7","ownerName":"示例成员","owner_missing":false,"lab":false,"protected":false,"unassigned":false}],
  "keys": [{"id":"81","user":{"name":"示例成员"},"lab":true,"labels":["lab 共用","个人设备"],"reusable":false,"minutes":32}],
  "lab_nodes": [{"label":"sample-screen","ipv4":"192.0.2.8","ipv6":null,"state":"off"}]
}
```

上面合并列出四种结构。实际个人页不传可选成员名单，管理页的 `lab_nodes` 为空。

## 写请求

使用同站表单 POST，带 `csrf`。成员和 lab 两字段均须提交一次。空成员传空字符串，开关用值为 `true` 或 `false` 的单选组，不要用同名隐藏字段叠加复选框。保存前显示旧归属、新归属和共用状态，提醒「会改变设备之间能否连接」。

| POST | 表单字段（除 csrf） | 成功 |
| --- | --- | --- |
| `/manage/network/labels` | `id=701&member_id=sample-7&lab=false`。可选 `next=/manage/members/sample-7` | 302 回管理列表或指定成员页 |
| `/manage/network/key` | `member_id=sample-7&lab=true&os=unix`，选归属、lab 或两者 | 200，原一次性接入码页 |
| `/network/key` | 不再签发 | 403，添加设备请找网络管理员 |
| `/network/node`、`/manage/network/node` | 保留 `id`、`action=rename/expire/delete`，改名另带 `name` | 302 回原列表 |

403 表示无权或表单过期，400 常见提示有「请选择归属成员或设为 lab 共用。」「请选择已启用的成员。」「设备不存在，请刷新列表。」清空归属且不共用时，后端用无额外授权的标记表示未分配。提交后若显示「结果没确认，请刷新」，回列表核对，不自动重发。修改归属不改变成员身份。签发只需选已启用的成员或 lab 共用。

## 成员详情和角色

在 `/manage/members/<id>` 中，`member.roles['items']` 的 `key == 'network_admin'` 项新增 `source`（继承时为「随 STARGATE 管理员」）、`editable`。继承时显示来源且不渲染独立开关。列表内联详情可直接判断 `portal.get('amax_role') == 'admin'`。沿用 `owner_only` 暂停委派。成员详情的 `member_devices` 仅给网络管理员，`state == 'unavailable'` 时显示「暂时读不到」，不要展示零台。调整角色或旧服务授权不会让设备过期。主动停用或删除主站账号继续撤销本人设备和待用码，双标签设备保留 lab 并列在结果里。

## 本地预览

在后端分支已合入的工作树，按 README 准备虚拟环境后运行下面一行。使用合成账号、模拟 Headscale 和临时数据库，只监听本机。

```sh
.venv/bin/python -B tests/preview_tail.py
```

打开终端打印的本机地址。可切换管理员、有个人设备的成员和只有共用设备的成员。旧模板不会自动显示新增字段。并行开发时，在后端工作树执行同一命令并追加 `--ui ../portal-tail-ui`，会从指定的本地工作树读取模板及静态文件。
