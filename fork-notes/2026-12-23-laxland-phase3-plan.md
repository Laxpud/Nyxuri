# Laxland 桌面仓独立改造方案（Phase 3）

> 状态：方案已对齐（2026-12-23，`zed` 已确认保留并精简，开始执行）  
> 上位需求：[多平台环境与桌面仓库重构需求](2026-12-22-env-architecture-requirements.md)

---

## 1. 目标身份与分支规则

### 1.1 全栈改名：`laxland`

仓库对外名称与内部工程标识统一收口为单短词 **`laxland`**（不绑定具体合成器或 Shell，消除连字符/下划线割裂）：

| 层级 | 原名称 | 目标名称 |
| --- | --- | --- |
| GitHub 仓库 / 项目名 | `Laxpud/Nyxuri` | `Laxpud/laxland` |
| Python 包与 CLI | `nyxuri` | `laxland` |
| 配置与脚本目录 | `~/.config/nyxuri` | `~/.config/laxland` |
| 状态与 Vault 目录 | `~/.local/state/nyxuri` | `~/.local/state/laxland` |
| Fish 速查助手 | `nyxhelp` | `laxhelp` |

### 1.2 分支与远程规则（对齐 `agent-docs-maintainer`）

- **仅保留两个长期分支**：
  - `dev`：日常开发与自用分支；大改动或并行实验按需从 `dev` 切特性分支（`feat/*`、`fix/*`、`refactor/*`）或 `git worktree`。
  - `main`：稳定可发布与对外分享态；未经明确授权不直接在 `main` 上编辑。
- **旧分支与远程清理**（改造验收后经用户确认执行）：
  - 用验收通过的 `dev` 推进/切正为新 `main`；
  - 清理历史分支 `laxpud`、`backup/*`、`codex/*`（含 `/home/laxpud/.codex/worktrees/ubuntu-pr-greeter-theme/Nyxuri`）；
  - 删除本地 `upstream` 远程（保持仓库彻底独立；未来若需按 Fork & Trim 抽抄 `ech678/NyxNiri` 某配方，临时在 `/tmp` 浅克隆拷入即可）。

---

## 2. 模块裁留与插件命名矩阵

原则：**先做减法裁掉不用的模块，再做全栈改名**，将改名引用面直接压减近半。

### 2.1 顶层目录与脚手架

| 模块 | 处理 | 说明 |
| --- | --- | --- |
| `nyxuri/` → `laxland/`、`install.sh`、`tests/` | **保留并改名** | 多发行版部署引擎、Vault、Form、TUI 与单测底座 |
| `packaging/` | **保留并改名** | 保留 Arch 打包支持，确保 Arch / Debian(Ubuntu) / RedHat(Fedora) 三大系完整 |
| `shell/` | **淘汰删除** | 上游自研 Quickshell（占 199 处引用），当前主力为 Noctalia，彻底卸载维护包袱 |
| `tools/prepare-pr.py` + `.pr-exclude` | **淘汰删除** | 专用于反向向上游提 PR 的剥离脚本，独立仓库不再需要 |
| `humans-wiki/`、`notes/`、`llms-wiki/` | **延后重构** | Step 5 文档收口阶段统一精简并重建独立文档体系 |

### 2.2 插件清单与中性改名

| 插件 | 处理 | 目标 ID / 归属 |
| --- | --- | --- |
| `niri`、`umbriel`、`mango` | **保留并对齐** | 三套 Wayland WM 均保留，统一键位与基础规则 |
| `noctalia`、`greeter`、`xdg-desktop-portal`、`theme` | **保留** | 核心桌面壳、登录器、Portal 与基础模板底座 |
| `fcitx5-rime`、`kitty`、`fish`、`fastfetch`、`starship`、`wallpapers` | **保留并升级** | 桌面输入法框架、终端、Shell 美化与壁纸 |
| `laxpud-gtk`、`laxpud-qt`、`laxpud-icons` | **中性改名** | **`gtk-theme`**、**`qt-theme`**、**`icons`**（对外分享去个人 ID 绑定） |
| `nautilus`、`mpv` | **新增独立插件** | **`nautilus`**、**`mpv`**（见第 3.2、3.3 节） |
| `zed` | **保留并精简** | 保留 `plugins/zed/`；移除 `LXGW WenKai Mono` 回退字体，使用 `terminal.font_size: 16.0` 与 `soft_wrap: "editor_width"` |

---

## 3. 核心功能改造细则

### 3.1 三 WM 快捷键统一与体验升格（Niri / Umbriel / Mango）

#### 统一移动与工作区体系

核心规则：**`Mod` = 切焦点，`Mod+Shift` = 带着当前窗口走，`Mod+Ctrl` = 屏内不越界微调/交换，`Mod+Shift+Ctrl` = 强制一步甩屏**。

| 快捷键 | 统一语义 | Niri | Umbriel | Mango |
| --- | --- | --- | --- | --- |
| `Mod + 方向` | 切焦点 | 智能聚焦（撞边跨屏/跨区） | 智能聚焦（撞边跨屏/跨区） | `focusdir`（屏内聚焦） |
| `Mod + Shift + 方向` | 主力移动窗口 | 智能搬运（撞边跨屏/跨区） | 智能搬运（撞边跨屏/跨区） | `move_client`（布局内挪位） |
| `Mod + Ctrl + 方向` | 屏内精准调整（绝不跨屏） | 屏内/列内移动（撞墙停住） | 屏内/列内移动（撞墙停住） | `exchange_client`（原地互换） |
| `Mod + Shift + Ctrl + 方向` | 强制甩到相邻显示器 | `move-column-to-monitor-*` | `column-move-to-output-*` | `tagmon`（补齐四方向） |
| `Mod + 1..9` | 切换工作区 | `focus-workspace 1..9` | `workspace-switch --index 1..9` | `view 1..9` |
| `Mod + Shift + 1..9` | 携带窗口到工作区 | `move-column-to-workspace 1..9` | `column-move-to-workspace --index 1..9` | `tag 1..9`（修复原 `Alt+1..9` 冲突） |

#### 统一核心功能与截图转接

- **关闭窗口**：三端统一 `Mod+Q`，Niri 显式补齐 `repeat=false` 防误连杀。
- **居中**：三端统一 `Mod+C`（Niri `center-window` / `center-column`、Mango `centerwin`、Umbriel 对应居中或腾空）；原配对的 `Mod+Z` 左移焦点同步腾空。
- **最大化 / 全屏 / 星环 / Scratchpad**：三端统一 `Mod+F` 最大化、`Mod+Shift+F` 全屏、`Mod+A` Orbit 星环启动器、`Mod+Grave` (`~`) Scratchpad（修齐 Mango 原来 `Mod+F`/`Mod+A`/`Mod+Ctrl+A`/`Mod+Grave` 的错位）。
- **截图统一网关**：收进 `~/.config/laxland/scripts/shell-action.sh`（支持 `screenshot-region` / `screenshot-fullscreen` / `screenshot-window`；检测到 Noctalia 时调用冻结框选标注与全屏静默复制，无 Noctalia 时按当前 WM 回退原生截图）。三端统一绑定：
  - `Print` / `Mod+Shift+S`（`repeat=false`）：区域截图
  - `Ctrl+Print` / `Mod+Ctrl+S`（`repeat=false`）：全屏直接复制剪贴板
  - `Alt+Print`（`repeat=false`）：当前窗口截图
- **各 WM 专项收口**：
  - **Niri**：删除 Dolphin 浮动规则；将 `focus-ring` / 黑色 `shadow` 风格收编进 `glow` Form 形态；确认 `cursor` 已由 `icons` 插件（`icons.kdl`）接管并去重；清理不再需要的 `XDG_MENU_PREFIX "plasma-"`（若其他 KDE 应用有需要则归入 `qt-theme` 的 `qt.kdl`）；`Mod+Comma` / `Mod+Period` 升级为对称 `consume-or-expel-window-left/right`；补齐 `Mod+Escape allow-inhibiting=false { toggle-keyboard-shortcuts-inhibit; }`。
  - **Mango**：补齐 Nautilus 浮动窗口规则，尺寸对齐 Niri / Umbriel 的 `0.40 × 0.44` 比例。

### 3.2 新增独立插件 `plugins/nautilus/`

- **解耦装包**：将 `nautilus` 从 `plugins/xdg-desktop-portal/manifest.toml` 拆出，由 `plugins/nautilus/manifest.toml` 三端统一声明：
  - **核心包**：Arch / Ubuntu / Fedora 均声明 `nautilus`；
  - **Python 扩展绑定**：Arch `python-nautilus`、Ubuntu `python3-nautilus`、Fedora `nautilus-python`；
  - **视频缩略图**：Arch / Ubuntu 声明 `ffmpegthumbnailer`；Fedora 走第 3.5 节 RPM Fusion 提示策略。
- **内置轻量扩展**：部署单文件至 `~/.local/share/nautilus-python/extensions/`，为右键空白处与文件夹提供顶层菜单「在终端中打开」（优先 `$TERMINAL` → `kitty` → `ghostty`），替代跨发行版难维护的 `nautilus-open-any-terminal`，关闭插件时 Vault 干净撤回。
- **默认目录关联**：负责维护 `niri-mimeapps.list`（或会话级 MIME 片段）中的 `inode/directory=org.gnome.Nautilus.desktop;`。
- **明确边界（不管）**：
  - 不接管列表/树状视图等 `dconf` 偏好；
  - `Mod+E` 呼出与浮动窗口尺寸继续归各 WM `rules` 管理。

### 3.3 新增独立插件 `plugins/mpv/`

- **三端包声明**：Arch / Ubuntu / Fedora 声明 `mpv`（及可用的 `mpv-mpris`；Fedora 走 RPM Fusion 提示策略）。
- **配置收编**：将本机 `~/.config/mpv/` 通用部分（`mpv.conf`、`input.conf`、`scripts/` 中的 `uosc`/`memo`、`script-opts/`、`fonts/`）整编入插件模板，预留 `__custom__` 槽位（且不入库运行时日志如 `memo-history.log`）。
- **联动闭环**：与现有 Noctalia `mpv-uosc-theme.conf` 动态配色模板对接，并负责视频类型默认 MIME 关联。

### 3.4 `plugins/fish/` 与 `plugins/kitty/` 升级

- **`plugins/fish/`**：
  - **收编 `proxy` 工具链**：将 `~/.local/share/chezmoi/dot_config/shell/proxy-env.bash`、`proxy-status.bash` 收编进 `~/.config/laxland/scripts/`（跨 Bash/Zsh/Fish 复用），在 Fish 中暴露统一 `proxy {on|off|status}` 命令与补全，替代重复维护的代理函数。
  - **升格通用体验**：
    1. `fzf_preview_file_cmd` 跨发行版回退（`bat` → Ubuntu `batcat` → `cat -n`）；
    2. `ll` / `la` / `l` 别名（与 `eza` 兼容）与 `y`（Yazi 退出跟随目录，加 `command -q yazi` 守卫）；
    3. 幂等前置 `~/.local/bin` 到 `PATH`。
  - **清理上游残留**：移除原作者个人函数 `ask_agy`；`nyxhelp` 重命名为 `laxhelp` 并同步新键位与 CLI 提示。
- **`plugins/kitty/`**：
  - 主配置与 `__forms__/transparent/kitty.conf` 均升格 `mouse_map ctrl+scroll_up/down change_font_size all ±1.0`。
  - **字体探测回退机制**：优先使用 `Maple Mono NF CN`；通过插件 `post_install` 钩子与 `laxland doctor` 探测本机字体（`fc-list` / `fc-match`），缺失时在插件托管的局部配置片段中自动回退到 `JetBrains Mono` 并打印清晰的安装提示，避免 Kitty 直接落到系统默认 `DejaVu Sans Mono`。

### 3.5 Fedora 第三方源交互式预检（RPM Fusion + Terra）

更新原多发行版源策略，兼顾「不静默篡改系统源」与「开箱体验顺滑」：

- **源分层**：Fedora 官方源优先；涉及多媒体/音视频/缩略图等（如 `ffmpegthumbnailer`、`mpv`、`ffmpeg`）优先依赖 **RPM Fusion**；其余官方与 RPM Fusion 均缺失的桌面包（如 `matugen` / 特定工具）走 **Terra** 源。
- **交互式提示与授权门禁**：
  - 在预检（`laxland doctor` / 安装前 preflight）探测当前 Fedora 是否已启用所需的 RPM Fusion / Terra 源；
  - 若缺失，明确列出「需要哪个源、服务于哪些插件/包、以及将执行的确切启用命令」，**交由用户交互决定是否现在开启**；
  - 用户确认开启后才执行启用并继续；用户拒绝时绝不静默篡改系统配置，而是清晰展示受影响项并按可见失败规则中止或跳过对应可选插件。

---

## 4. 与 `Laxpud/dotfiles` 的防冲突收口清单

严格遵守「同一文件路径绝不双管」铁律。待本仓改造并验收完成后，同步从 `Laxpud/dotfiles` 清理已升格/收编项：

| `Laxpud/dotfiles` 原路径 | 清理动作 | 保留在 `dotfiles` 的部分 |
| --- | --- | --- |
| `dot_config/kitty/__custom__.conf` | 升格完毕后清空/移除 | 无（除非未来新增纯个人 Kitty 项） |
| `dot_config/niri/__custom__.kdl` | 移除已升格项（`cursor`、`layout`、`Mod+C`、截图、`XDG_MENU_PREFIX`、Dolphin） | 仅留纯个人/机器绑定项（或留空） |
| `dot_config/niri-mimeapps.list` | 移交本仓 `nautilus` + `mpv` 管理后删除 | 无 |
| `dot_config/fish/conf.d/__custom__/30-functions.fish`、`40-plugins.fish` | 移除已升格的 `proxy`、`y`、`ll/la/l`、`fzf_preview_file_cmd` | 保留 `10-environment.fish`（`environment.d`/Homebrew/Cargo）、`20-devtools.fish`（Conda/`mise`） |
| `dot_config/shell/proxy-env.bash`、`proxy-status.bash` | 视跨 OS（macOS/非桌面 Linux）需求：若跨机仍需独立 `proxy`，改为检测 `~/.config/laxland/scripts/` 或保留在 `dotfiles` 仅由 Bash/Zsh 用、本仓不写同一路径 | 严禁写同一路径 |
| `packages.toml` 中重复的 `mpv` / `nautilus` | 移出个人仓桌面机清单，归 `laxland` 插件管理 | 保留非桌面跨平台软件清单 |

---

## 5. 分阶段执行路线

### Step 1：分支起手与减法瘦身（串行，在 `dev` 上）
- [ ] 从当前 `laxpud` 切出新分支 `dev`。
- [ ] 删除 `shell/`、`tools/prepare-pr.py`、`.pr-exclude`；保留并精简 `plugins/zed/settings.json`（移除 `LXGW WenKai Mono`，设置 `terminal.font_size: 16.0` 与 `soft_wrap: "editor_width"`）。
- [ ] 清理引用已删模块的测试与入口，确认当前定向单测全绿。

### Step 2：全栈改名 `laxland` 与中性插件名（串行）
- [ ] 完成 `nyxuri` → `laxland` 全栈改名（源码包、CLI、`install.sh`、`packaging/`、插件脚本与模板、路径常量、单测与测试夹具）。
- [ ] 重命名插件：`laxpud-gtk` → `gtk-theme`、`laxpud-qt` → `qt-theme`、`laxpud-icons` → `icons`。
- [ ] 运行全量单测 + `HOME=$(mktemp -d)` 沙箱部署，锁定零断链的 `laxland` 干净基线。

### Step 3：四大功能块并行改造（适合 `/swarm` 4 Worker + 1 Verifier）
基线稳定后按互不撞文件边界拆成 4 条并行线：
- [ ] **Track A（三 WM 键位与规则）**：统一 `niri` / `umbriel` / `mango` 键位矩阵、截图网关 `shell-action.sh`、Niri 升格与 Mango Nautilus 浮动规则。
- [ ] **Track B（`nautilus` & `mpv` 新插件）**：拆分并实现 `plugins/nautilus/`（含右键打开终端 Python 扩展与目录 MIME）与 `plugins/mpv/`（配置模板、`__custom__`、视频 MIME 与 Noctalia 配色对接）。
- [ ] **Track C（`fish` & `kitty` 升级）**：Fish 收编 `proxy` 工具链与通用函数/补全并清理 `ask_agy`/`laxhelp`；Kitty 升格 `Ctrl+滚轮` 与 `Maple Mono NF CN` 探测回退 `JetBrains Mono` 机制。
- [ ] **Track D（Fedora RPM Fusion + Terra 交互预检）**：实现预检探测、清晰提示与用户授权门禁，补齐 `tests/pkg/` 单测覆盖。
- [ ] **Verifier 交叉验收**：逐线核对 diff、契约不变量（零软链、`__custom__` 保留、`/home/user` 占位符、参数形状断言）并跑全量单测 + 沙箱 `on/off` 撤回测试。

### Step 4：本机联调与 `Laxpud/dotfiles` 同步收口
- [ ] 本机 Ubuntu 切换并验证 `laxland` 部署与 `laxland doctor` 全绿。
- [ ] 按第 4 节清单同步清理 `Laxpud/dotfiles` 重复配置，确认 `chezmoi diff` 与 `laxland doctor` 双端零冲突。

### Step 5：文档重写、分支切正与 Fedora 实机验收（改造稳定后）
- [ ] 重写独立对外分享 `README.md` / `README.zh-CN.md`（Arch/Ubuntu/Fedora 矩阵、第三方源说明、快速试装与 Vault 撤回、致谢上游 `ech678/Nyxuri`）与 `AGENTS.md`（对齐 `main`/`dev` 规则），精简重组文档目录。
- [ ] 经用户确认：将 `dev` 推进为新 `main`，清理旧分支（`laxpud`、`backup/*`、`codex/*` 与遗留 worktree）及 `upstream` 远程，完成 GitHub 仓库改名。
- [ ] Fedora 实机全链路演练：
  - [ ] Layer 0–1：无代理按 NAS `bootstrap/README.txt` 冷启动；
  - [ ] Layer 2–3：恢复 `age` 私钥并 `chezmoi init --apply Laxpud/dotfiles`；
  - [ ] Layer 4：按新 README 部署 `laxland`（实测 RPM Fusion + Terra 交互提示、插件 `on/off` 撤回）；
  - [ ] 双机 Rime 演练：验证 Ubuntu / Fedora 不同 `installation_id` 下经坚果云 `~/Nutstore Files/RimeSync` 双向合并新词无冲突。
