# 切换媒体服务时重建外部账号映射

先关闭观看入口，停止新旧同步器，暂停目录变更。准备好相互独立的同步器状态目录。保留旧状态用于回退。以下命令在配置了 `PORTAL_CONFIG` 的门户环境执行。

```sh
python -m identity.remap_media
python -m identity.remap_media --apply
```

先核对预览数量。即使入口处于维护状态，仍按开启时的观看资格判断。跳过独立管理员、停用账号、未实名账号及无资格成员。只清除 `attributes.portal.provisioning.media.external_id`。不更改权限、其他同步字段或媒体服务里的账号。

写入前把涉及的目录主键、门户编号和原外部编号一次性备份到门户数据库旁的 `media-remap-*.json`，权限 0600。也可用 `--backup` 指定受限目录下的全新文件。备份失败不写目录。目录逐人更新，中断后保留首份备份，先核对已变更的范围。

只启动带新状态目录的新同步器。核对外部账号和执行确认。用明确的账号编号对应表迁移观看记录，验收后才开入口。新同步器已开户后禁止再执行清除。

## 退回

停止新同步器并保持入口关闭。只用本次切换前的可信备份。以下变量是受限目录中的文件路径。

```sh
python -m identity.remap_media --restore "$ORIGINAL"
python -m identity.remap_media --restore "$ORIGINAL" --apply --backup "$BEFORE_RESTORE"
```

仅恢复同一成员的外部编号。若当前编号均已清空，可省略回退时的 `--backup`。替换已写回的新编号时必须另存当前映射。身份或资格改变应先核对。再以保留的原状态启动旧同步器，确认恢复后才开放入口。
