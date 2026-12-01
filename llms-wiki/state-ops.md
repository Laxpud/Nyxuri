# State Ops — 快照生命周期与勾选式卸载

> 状态域三件事：store（fail-closed 状态存储 `state.json`）、snapshot（30 个滚动快照，防灾回滚点）与 uninstall（受保护备份 + 勾选式清理）。
> 源码：`nyxuri/state/store.py`、`nyxuri/state/backup.py`、`nyxuri/state/uninstall.py`；CLI 动词见
> [operation-map](operation-map.md)。

---

# 状态存储（store）

`nyxuri/state/store.py` 采用 **fail-closed** 契约：

- `store_path()` 拒绝带符号链接父目录的路径；`_read_raw()` 拒绝符号链接或非普通文件形式的 `state.json`。
- 每次读取后经 `validate_state()` 校验 `plugins` / `forms` / `sources` 结构、合法插件 id、形态名与受管相对路径。
- 若 `state.json` 为损坏 JSON 或校验失败，引擎将原始字节以 `0o600` 权限抢救保留为 `state.json.corrupt-<sha256>`（`O_CREAT | O_EXCL`），随后抛出 `StateError` 中止流程，绝不静默返回空字典覆写现有状态。

---

# 快照（snapshot / rollback）

## 快照存储拓扑

所有状态信息放在 Nyxuri 自己的目录内，不在 `~/.config/` 根目录散放元数据：

```
~/.config/nyxuri/backups/
├── snapshot_20260912_140000/
│   ├── niri/
│   ├── kitty/
│   └── noctalia/
└── pre_rollback_20260912_143000/
```

## 核心机制

### 1. 自动容量修剪 (Prune)
- **硬限制**：`MAX_SNAPSHOTS = 30`。
- 每次创建新快照后，按时间戳升序排序，自动删除最旧的历史快照，防止磁盘无限膨胀。
- **保护机制**：支持传入 `protected_snapshot`，当前正在操作的目标快照绝不被意外 prune。

### 2. 回滚前自保 (Pre-rollback Safety)
执行 `rollback_configs()` 从历史快照还原配置之前，引擎会**强制为当前实机配置生成一份 `pre_rollback_` 快照**。回滚错版本时，可以从这份快照恢复回滚前的配置。

### 3. 精确恢复与参数化保留模式 (Preserve Custom Contract, #56)
调用 `atomic_replace_item` 执行回滚还原时，默认传入 `preserve_custom=False`：
- 回滚默认还原快照当时的状态，不混入之后新增的自定义文件，确保还原一致性。
- 参数化显式保留（#56）：若用户显式指定 `--keep-custom`，则保留当前实机侧产生的 `*__custom__*` 自定义文件并在终端明确提示，兼顾灵活性与安全性。
- 回滚同样不走所有权 carry（#139）：裸调用默认 `carry=False`，受管文件精确还原快照内容，不保留实机侧偏离快照的改动（回滚前已有 `pre_rollback_` 快照兜底）。

### 4. 版本化快照与路径校验（`SNAPSHOT_VERSION = 3`）
`backup.py` 生成带 `snapshot.json` 清单的 v3 快照（按文件权限+SHA-256、符号链接目标与目录记录指纹），并通过 `checked_path()` 拒绝带符号链接父目录或越界路径；历史无清单快照继续保持只读兼容。回滚前会先后校验目标快照与刚创建的 `pre_rollback_` 安全快照，并确认准备期间快照未被篡改。

## CLI 接口

```bash
nyxuri snapshot [note]                  # 创建新快照
nyxuri snapshot list                    # 列出所有可用快照（带序号与时间）
nyxuri snapshot delete [index]          # 删除指定序号的快照
nyxuri rollback [index] [--keep-custom] # 回滚到指定快照（默认精确恢复，可选显式保留自定义配置）
```


---

# 卸载（uninstall）

## 勾选清单

默认勾选 = `cli` 与已登记/有受管文件的插件（`plugin:<uid>`，对应原 standard 范围）。其余默认不勾。

```
用户配置                 Nyxuri 自身              插件（已登记且活跃或有受管文件）
[ ] nyx_dir              [✓] cli                  [✓] <plugin_id>
[ ] archives             [ ] state
                         [ ] cache
```

## CLI 适配

- `nyxuri uninstall`（无参）→ 交互勾选清单（默认 standard 范围）
- `nyxuri uninstall --all`（或 `purge` / `--purge` 参数）→ 跳过勾选、全选 + 确认
- 非交互式（管道，非 TTY）→ 使用 standard 默认勾选范围
- 检测到 system 模式 → 清单末尾提示通过包管理器卸载系统包（Arch 提示 `sudo pacman -R nyxuri-git`）

## 受保护卸载备份（`uninstall-backups`）与执行顺序

卸载前若勾选了 `state` 或 `nyx_dir`，引擎要求同步选中全部已管理插件（避免卸载后遗留孤立启用状态）。开始执行前，`uninstall_nyxuri()` 会先创建 `pre-uninstall safety snapshot`，校验后复制到 `~/.local/state/nyxuri/uninstall-backups/<快照名>`（`0o700` 目录）并二次校验；随后所有勾选插件统一走 `engine.plugin_off(uid, cascade=...)` 停用并运行各自的 `post_remove` 钩子。即便用户勾选了删除 `nyx_dir` 与 `state`，`uninstall-backups/` 目录也会被保留在恢复路径保护集内，不会被一并清空。

```
1. 安全快照与保护副本    创建 pre-uninstall 快照并校验拷贝至 ~/.local/state/nyxuri/uninstall-backups/
2. 插件停用 FIRST       selected_plugins 统一执行 engine.plugin_off（先归档与抹白，再跑 post_remove 钩子）
3. nyx_dir              ~/.config/nyxuri/（跳过受保护的共享生活区与 uninstall-backups；清理历史 NyxNiri/nyxniri）
4. archives             只删预存的 *_archive_* 历史归档
5. cli                  ~/.local/bin/nyxuri（及匹配的 nyxniri / nyxuri-shell 符号链接）
6. state                ~/.local/state/nyxuri/（保留 uninstall-backups/；在所有插件钩子完成之后执行）
7. cache                ~/.cache/nyxuri/（连带清理历史小写目录 ~/.cache/nyxniri）
```

**核心时序**：插件钩子先于 `nyx_dir` 与 `state` 删除——`fcitx5-rime`、`greeter` 等插件的 `post_remove` 需要读取状态目录或备份记录，因此 `state_dir` 必须存活到插件停用全部完成之后；而 `uninstall-backups/` 在整个卸载完成后仍然保留，作为事后人工恢复的最后保险。
