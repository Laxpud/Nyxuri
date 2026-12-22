# 本 fork 规则

> `Laxpud/Nyxuri` 现为**独立演进的多发行版 Linux Wayland 桌面配置仓库**（面向个人日常使用与对外公开分享），停止对上游 `ech678/NyxNiri` 做全库合并；跨平台个人配置、软件供给、个人脚本与 Rime 词库归独立个人仓 `Laxpud/dotfiles`（`chezmoi`），完整需求与边界见 [多平台环境与桌面仓库重构需求](../fork-notes/2026-12-22-env-architecture-requirements.md)。通用架构、文档宪章、文案风格与测试规范仍遵循 [AGENTS.md](../AGENTS.md)、[docs-charter](docs-charter.md)、[writing-voice](writing-voice.md) 与 [testing](testing.md)，本页不复述。

## 分支职责

| 分支 / 远程 | 用途与边界 |
| --- | --- |
| `upstream` | 原作者仓库（`ech678/NyxNiri`），**仅作只读参考远程**，按需 `git fetch upstream` 抽抄新合成器/桌面配方（Fork & Trim），不再做全库 `git merge upstream/main`，不直接推送 |
| `origin` | 个人仓库（`Laxpud/Nyxuri`），日常开发与对外分享推送至此 |
| `main` | 上游只读基线快照（不提交多发行版适配或个人文件；不再强制定期合入 `laxpud`） |
| `laxpud` | 主开发与对外分享分支，保留 Arch + Ubuntu + Fedora 适配、多发行版引擎与含 Linux 美化的桌面插件；跟踪 `origin/laxpud` |
| `backup/*` | 操作前恢复点（如 `backup/before-upstream-YYYYMMDD`），不继续开发、不提 PR；遗留 `codex/backup-*` 保持原样 |
| `pr-*`（不限前缀） | 仅在偶发需要向上游回馈独立小补丁时按需使用（[prepare-pr.py](../tools/prepare-pr.py) / [PR 分支指南](pr-branches.md) 保留为低频可选工具） |

**禁止无评估对 `laxpud` 执行全库 `git merge upstream/main` 或以对齐 `main` 为由 `reset`/强覆**；吸收上游新能力统一走下方「按目录抽抄（Fork & Trim）」流程。

## 双仓边界与上游抽抄规范

- **与 `Laxpud/dotfiles` 的职责边界**：
  1. 本仓只管「换陌生人也能直接用、且只在 Linux Wayland 桌面生效的视觉/会话层」（含 Niri / Umbriel / Noctalia / Shell / 主题 / 图标 / 输入法框架及含 Linux 美化的插件）；跨 OS 基础配置、常用软件安装、个人运维脚本、Rime 个人配置与词库归 `Laxpud/dotfiles`。
  2. **同一文件路径绝不双管**：本仓管主配置，个人仓跨层微调一律落进 Nyxuri 原生保留的 `__custom__` 槽位。
- **从 `upstream` 按目录抽抄（Fork & Trim）**：
  1. `git fetch upstream` 后先只读比对目标插件或文件差异；
  2. 按目录/文件定向拷入（如 `git checkout upstream/main -- plugins/<name>`），不整库合入上游引擎与 TUI 重构；
  3. 按下方多发行版适配规则补全 `[platforms.ubuntu]` / `[platforms.fedora]` 声明并运行对应定向单测。

## 自治与先确认边界

- **直接执行**：核对本地/远程 Git 状态、只读检查与 `prepare-pr.py --dry-run`、请求范围内的代码与文档修改、运行改动对应的定向单测。
- **先确认再执行**：
  - `git commit`、`git push` 或改写已推送历史（rebase / force-push）；
  - 删除任意 `backup/*`（含历史 `codex/backup-*`）或修改 `.pr-exclude`；
  - 用 `prepare-pr.py --create` 生成 PR 分支、提交 GitHub PR；
  - 修改宿主机显示管理器、polkit 或其他系统级配置。
- **上游历史冲突**：若上游改写历史，先建 `backup/*` 并说明差异，再按用户指令处理。
- **状态汇报**：Git 操作后分开报告本地分支、远程状态与暂存/提交/推送结果，不把本地同步或 `--dry-run` 说成远程已完成。

## 多发行版适配规则

各发行版的包映射、实测坑点与验证状态见 [多发行版兼容](distro-compatibility.md)；适配与后续维护遵守以下规则：

1. **只支持官方维护期内的可变发行版**：不适配 EOL；Fedora 仅支持官方维护期内的传统 `dnf`/`dnf5` 稳定版，拒绝 EOL、Rawhide 与 `rpm-ostree` / Atomic / `bootc` 不可变系统。
2. **不自动引入第三方源**：禁止自动添加 PPA / COPR / Terra / RPM Fusion、导入签名密钥或修改系统源配置；改由用户自行配源，引擎只消费已配置源或做只读校验。
3. **显式声明，失败可见**：除无包依赖的纯状态 `runtime` 插件外，非 Arch 插件必须在 `[platforms.<distro>]` 显式声明，禁止回退 Arch/AUR 包名；依赖缺失、版本不兼容或插件不支持时在供给或部署前说明原因并中止，禁止 `--skip-unavailable` 或静默跳过。
4. **依赖来源优先级**：发行版官方仓库 > 统一维护的社区源（如 Fedora Terra）> 特定单包 COPR > 手动探测（仅限纯数据、字体或轻量单文件）。
5. **验证成本分级**：默认跑改动对应的定向单测（`tests/pkg/`、`tests/deploy/` 等）；仅当包供给、权限、SELinux 或真实 hook 无法靠单测确认时才用隔离容器/VM，不默认执行全套图形实机验收。

## 本 Fork 增量约定

- **钩子自治**：桌面外部产物由各插件 `hooks/` 本地自管，状态与归属标记写到 `~/.local/state/nyxuri/` 下的插件局部文件，禁止重建全局 `owned_outputs.py`。
- **注释与文案语言**：Python 源码、脚本与钩子的注释和 docstring 用简洁英文，只写“为什么”与边界；`llms-wiki/` 与中文正式文档用自然中文并保留规范英文标识符。
- **上游文档落位**：多发行版摘要仅写进 [README.md](../README.md) / [README.zh-CN.md](../README.zh-CN.md)「Other Distributions / 其他发行版」与 [ROADMAP.md](../ROADMAP.md) 对应编号项（`U1` / `F1`），不侵入上游安装流程；个人调查、排错与验收记录归入 [fork-notes/](../fork-notes/README.md)（`YYYY-MM-DD-topic.md`，完成后标冻结日期，不进 `llms.txt` 与上游 `archive/`）。
- **PR 公共索引核对**：`AGENTS.md` 与 `llms-wiki/llms.txt` 随 `.pr-exclude` 排除以保留上游版本；提多发行版 PR 时须在 PR worktree 中手工补齐上游 `llms.txt` 的正式页索引并确认无指向已排除文件的断链（细则见 [PR 分支指南](pr-branches.md)）。
- **规则维护与冲突**：本 fork 规则只维护本页，根 `AGENTS.md` 只保留一条入口链接，不向保持上游原样的 `main` 注入本页；若本页与上游规则含义冲突，指出文件路径与原句后按用户指令裁决。
