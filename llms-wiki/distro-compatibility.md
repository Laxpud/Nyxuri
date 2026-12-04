# 多发行版兼容

> 本页是 Ubuntu 与 Fedora 兼容性、依赖供给与实测边界的统一参考，运行时行为与包映射以 `nyxuri/system/platform.py`、`nyxuri/system/pkg.py` 与 `plugins/*/manifest.toml` 为准；阶段进度只在 [ROADMAP](../ROADMAP.md) 维护。

## 跨发行版适配总表

以下为全部 16 个插件、核心工具链与 Nyxuri Shell 运行时的当前供给方式（Arch/CachyOS 原有顶层 `packages` / `packages_aur` 声明与 `packaging/` AUR 流程保持不变）：

| 项目 | Ubuntu（26.04） | Fedora（44 / 45 稳定版） | 关键备注 |
| --- | --- | --- | --- |
| **核心依赖** (`core_requirements`) | 官方 APT 15 项 + 手动 `JetBrainsMono Nerd Font` | 官方 RPM 14 项 + 手动 `starship`、`JetBrainsMono Nerd Font` | Fedora `ffmpeg-free` 可由已装 `ffmpeg` 满足；`mpvpaper` 属可选视频壁纸能力，不进核心 |
| **Nyxuri Shell 运行时** (`shell_runtime_requirements`) | APT 9 项（`quickshell` 等需预配源）+ 手动字体 2 项 | 官方 RPM 8 项 + 手动字体 2 项 | 手动字体均为 `Material Symbols Rounded` / `Outlined`；Fedora 官方 `matugen 3.1.0` 不兼容，见下 |
| `niri` | 需预配 APT 源（`niri`） | 官方 RPM（`niri`） | 蓝图要求 Niri `>= 26.04`；Fedora 44 须启用 `updates` 源 |
| `mango` | 不支持（`supported = false`） | 不支持（`supported = false`） | Fedora 官方无包；Terra `0.19.8` 尚不支持 `dwindle_smart_resize` |
| `noctalia` | 需预配源（`noctalia`）+ 官方 APT 5 项 | 官方 RPM 5 项 | Fedora 44 须启用 `updates` 源获取 Noctalia v5；Ubuntu 额外拆分 `python3-gi-cairo` |
| `theme` | 手动探测（`adw-gtk3`） | 官方 RPM（`adw-gtk3-theme`） | Ubuntu 探测系统或用户主题目录下的 `adw-gtk3` / `adw-gtk3-dark` |
| `xdg-desktop-portal` | 官方 APT 3 项 | 官方 RPM 6 项（含 `-wlr`、`gnome-keyring`、`nautilus`） | `merge` 仅部署合成器专属路由，不覆写用户自改 `portals.conf` |
| `fcitx5-rime` | 官方 APT 7 项 + 手动 `rime-ice` | 官方 RPM 9 项 + 手动 `rime-ice` | `merge` 目标 `~/.config/fcitx5`；`rime-ice` 探测 `rime_ice.schema.yaml` |
| `greeter` | 需预配源（`noctalia-greeter`）+ 官方 APT（`greetd`） | 不支持（`supported = false`） | Ubuntu 由系统包持有 TOML 与 `_greetd`；Fedora 尚未验收 hook 与 SELinux 集成 |
| `fish` | 官方 APT（`fish`、`curl`、`tar`） | 官方 RPM（`fish`、`curl`、`tar`） | 显式声明 `curl`、`tar` 供 Fisher 钩子运行 |
| `starship` | 官方 APT（`starship`） | 手动探测（`starship`） | Fedora 官方无包，可由 Terra 或手动二进制提供 |
| `kitty` | 官方 APT（`kitty`） | 官方 RPM（`kitty`） | — |
| `fastfetch` | 官方 APT（`fastfetch`） | 官方 RPM（`fastfetch`） | — |
| `zed` | 手动探测（`zed`） | 手动探测（`zed`） | 探测 `zed` 可执行文件；Fedora 可由 Terra（`zed-cli`）或官方安装提供 |
| `wallpapers` | 无系统包（`packages = []`） | 无系统包（`packages = []`） | 外部壁纸包仅在执行 `hooks/install-pack` 时需 `git`；视频壁纸可选 `mpvpaper` |
| `laxpud-icons` | 无系统包（`packages = []`） | 无系统包（`packages = []`） | 本地资源与钩子自治 |
| `laxpud-gtk` | 无系统包（`packages = []`） | 无系统包（`packages = []`） | 个人 GTK3/GTK4 纯配色模板，经 Noctalia drop-in 钩子自治 |
| `laxpud-qt` | 无系统包（`packages = []`） | 无系统包（`packages = []`） | 个人 Niri Qt/KDE 动态配色与 Breeze 会话隔离，经 Noctalia drop-in 与 systemd 钩子自治 |

## 跨发行版共同边界

- **平台识别与严格映射**：`current_platform()` 读取 `/etc/os-release`（仅当 `ID` 缺失时才以 PATH 中的 `pacman` 回退判定 Arch，不因其他发行版偶然存在 `pacman` 误判）。除无包依赖的纯状态 `runtime` 插件外，非 Arch 插件一律经封闭子表 `[platforms.<distro>]` 声明（契约见 [manifest-schema](manifest-schema.md#平台依赖覆盖)），不回退 Arch/AUR 包名；`packaging/gen-deps.py` 只读顶层 Arch 字段。
- **不自动改源与安装前预检**：引擎绝不自动添加 PPA / COPR / Terra / RPM Fusion、导入密钥或刷新源索引。`on <plugin>` 在该插件装包与部署前校验其依赖闭包；`install full` 先安装核心依赖，再逐插件启用并按单插件粒度做依赖校验——任一环节存在缺失 `manual:` 或 `unsupported:` 时 `supply_blocked()` 直接中止，不静默跳过；`off` 仍只停用配置不卸载系统包。
- **手动资源探针**：`manual_resource_installed()` 对字体走 `fc-list` 精确字族名匹配（不做回退替代），对 `rime-ice` 查 `/usr/share/rime-data` 或 `$XDG_DATA_HOME/fcitx5/rime` 下的 `rime_ice.schema.yaml`，对 `adw-gtk3` 查主题目录，对命令查可执行文件。
- **XDG 布局与切壳预检**：仅支持默认 XDG 根目录布局，自定义 `XDG_*` 路径在写入前由 `validate_xdg_layout()` 拒绝（见[文件保留契约](file-preservation.md#xdg-根目录边界)）。切换 Nyxuri Shell 前统一执行 `preflight_shell()` 离屏 `qs` 模块探针，调试见 [Shell 开发指南](shell/development.md)。

## Ubuntu（26.04）

适配基线为 Ubuntu 26.04（`ubuntu`、官方风味及 `ID_LIKE` 含 `ubuntu` 均路由至 `ubuntu` 后端，但不保证衍生版源与桌面版本已验收）。

- **APT / dpkg 校验边界**：安装前先以 `dpkg-query` 核对 `ii` 安装状态，若请求包均已安装则不要求 APT 源索引；存在未安装包时再以 `apt-cache policy` 核对源索引与候选版本，索引不可用时报错中止。`nyxuri pkg upgrade` 执行 `sudo apt-get upgrade`，`remove` 执行 `sudo apt-get remove`（不含 `autoremove`、`purge` 或发行版升级）。
- **需预配第三方 APT 源**：`niri`、`noctalia`、`noctalia-greeter` 与 `quickshell` 需用户预先配置兼容 APT 源；Ubuntu 26.04 的 Noctalia 源须包含 `resolute-backports/` 以满足 wlroots 运行库依赖。
- **包拆分与插件细节**：
  - `theme` 声明 `packages = []`、`manual = ["adw-gtk3"]`，探测 `/usr/share/themes`、`~/.local/share/themes` 或 `~/.themes` 下的 `adw-gtk3` / `adw-gtk3-dark`。
  - `noctalia` 附带的 Orbit 使用 GTK3 `draw` 信号绘制 Cairo 内容，Ubuntu 将 GI 转换器拆为 `python3-gi-cairo`，因此清单同时声明 `python3-cairo`、`python3-gi-cairo`、`python3-gi`、`gir1.2-gtklayershell-0.1` 与 `wl-clipboard`；GTK CSS 钩子经 `~/.local/state/nyxuri/noctalia-gtk.owned` 校验归属，不覆盖用户自写样式。
  - `fcitx5-rime` 以 `morphology = "merge"` 部署到 `~/.config/fcitx5`（APT 7 项 + `manual = ["rime-ice"]`），钩子经 `~/.local/state/nyxuri/fcitx5-rime.owned` 仅清理未改动受管文件；仅当 `state.json` 已记录启用时，`hooks/activate` 才以 `0o600` 从旧 `~/.config/fcitx5-rime` 迁移 `profile` 与 `conf/classicui.conf`。
  - `mango` 声明 `supported = false`。
- **Greeter 边界**：Ubuntu 包由系统持有 `/etc/greetd/noctalia-greeter.toml` 与 `_greetd` 用户。启用前 `nyxuri/system/greeter.py:ubuntu_greeter_error()` 校验 TOML（命令指向 `/usr/bin/noctalia-greeter-session`、用户为非特权 `_greetd`）、二进制属主/权限及 `systemctl show greetd --property=ExecStart`；`/etc/polkit-1/rules.d` 权限为 `0750`，`read_root_file()` 以提权只读方式探测。`activate` 先备份已有 polkit 规则并写入仅允许本地活动会话中 `sudo` 组成员免密执行 `org.noctalia.greeter.sync-appearance` 的规则，同时仅切换下次启动的显示管理器并记录原值于 `/etc/greetd/nyxuri-display-manager`；`off` 严格按记录回滚显示管理器与原 polkit 规则（如存在），并保留软件包与 `/var/lib/noctalia-greeter` 数据。
- **会话与 TUI 限制**：Niri 26.04 未实现 GNOME portal 的 `InteractiveScreenshot`，portal 全屏截图仅支持单输出（双屏请用 Niri 自身快捷键）；渲染默认 `screenshot-path` 后引擎会预建本地化图片目录下的 `Screenshots`。本机缺少或过旧的 Textual 由 `nyxuri/tui/__init__.py:runtime_problem()` 拦截并回退行式 CLI。

## Fedora（44 / 45 稳定版）

- **支持范围与拒绝条件**：仅支持官方维护期内的传统可变 `dnf`/`dnf5` 稳定版（**F44+**，`ID=fedora`；`ID_LIKE=fedora` 衍生版不回退）。出现以下任一条件即判 `unsupported`，阻断包供给与整装流程（纯配置部署不触发包安装）：
  - `VERSION_ID < 44`（F43 及以下 EOL）或缺失/非数字版本号；
  - `RELEASE_TYPE != stable`（拒绝 Rawhide 等预发布版）；
  - 不可变或映像式变体：存在 `/run/ostree-booted`、`VARIANT_ID` 属显式拒绝集合（`silverblue` / `kinoite` / `sericea` / `onyx` / `sway-atomic` / `budgie-atomic` / `cosmic-atomic` / `iot` / `coreos`），或 `bootc status --json` 报告 `status.booted` 非空。
- **DNF / RPM 策略**：`dnf_command()` 优先 `dnf` 回退 `dnf5`；安装前经 `rpm -q` 与 `dnf --cacheonly repoquery --available` 预检（同时检查输出诊断，避免跳过失效源却静默返回 0）；`remove` 附带 `--setopt=clean_requirements_on_remove=False` 防止误清依赖；核心 `ffmpeg-free` 在本机已装 RPM Fusion `ffmpeg` 或 PATH 已有 `ffmpeg` 时自动视作满足。
- **官方源与 `updates` 门槛**：F44 须启用 `updates` 源才能获取 `niri >= 26.04`（F44 release 为 `25.11`）与 `noctalia` v5（`DependencyProbe` 与 `doctor` 通过 `niri --version` 与 `niri validate` 复核）；`cliphist`、`quickshell`、`matugen`、`adw-gtk3-theme` 与 `xdg-desktop-portal-wlr` 均在 F44/45 官方源中。
- **关键实测坑点**：
  1. **`matugen` 官方版不兼容**：F44/45 官方 RPM 为 `3.1.0`，不支持 Nyxuri Shell 调色脚本要求的 `--source-color-index` 与 `.default.color` 输出结构；`DependencyProbe.missing()`（由 `doctor` 与供给检查调用）探测 `matugen --source-color-index 0 image --help` 并在失败时报告不兼容。第三方 Terra 的 `matugen 4.2.0` 已验证完全兼容（Nyxuri 不自动启用 Terra）。
  2. **`python3-textual` 实测可用**：F44（`4.0.0`）与 F45（`8.1.1`）官方包均提供 `textual.content.Content`、`OptionList(compact=True)` 与 `BUILTIN_THEMES["textual-ansi"]`，解包实测全部 45 项无头 TUI 测试通过，无需强退行模式。
  3. **`mango`（`supported = false`）**：官方无包；Terra `0.19.8` 尚不支持蓝图 `plugins/mango/config.conf` 中的 `dwindle_smart_resize`。
  4. **`greeter`（`supported = false`）**：官方仅提供 `greetd`（账户 `greetd:greetd`，`/etc/polkit-1/rules.d` 权限 `0750`，SELinux Enforcing）；Terra 提供 `noctalia-greeter`（F44+），但尚未实现并实机验收 Fedora 专属启用/回滚与 `restorecon` hook。
  5. **手动与推荐来源**：`starship`、`zed`、`mpvpaper`（可选视频壁纸）与 `JetBrainsMono Nerd Font` 均不在官方源，可在启用 Terra 后获取（`zed` 二进制在 `zed-cli`）或手动提供；`rime-ice` 与 `Material Symbols Rounded / Outlined` 为纯手动数据/字体资源。
- **验证边界**：F44/45 包名、版本与二进制特性已对照官方及 Terra 仓库元数据、解包 RPM 与仓库单测核实，**尚未在真实 Fedora 图形会话完成登录验收**。
