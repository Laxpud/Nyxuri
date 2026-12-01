# Fedora 兼容

> 本页说明 Fedora 的支持范围、DNF/RPM 供给策略、Niri 版本门槛与插件边界，以 `nyxuri/system/platform.py`、`nyxuri/system/pkg.py` 与 `plugins/*/manifest.toml` 为准；进度只在 [ROADMAP](../ROADMAP.md#f1-fedora-4243-兼容) 维护。
> **验证边界**：本页规格已对照 Fedora 41–43 官方 Everything / Updates 仓库元数据与仓库隔离单测核验，**尚未完成 Fedora 真实图形登录会话实机验收**。

## 支持范围与不可变变体拒绝

仅支持传统的、使用 `dnf` / `dnf5` 与可变根文件系统的 Fedora（如 Workstation / Everything，`/etc/os-release` 的 `ID=fedora`）。`ID_LIKE=fedora` 的衍生系统（如 RHEL）不会回退到 Fedora 后端。

以下不可变或映像式 Fedora 变体在写入任何配置或调用包管理器前直接判定为 `unsupported`：

- 存在 `/run/ostree-booted`；
- `VARIANT_ID` 属于 `silverblue`、`kinoite`、`sericea`、`onyx`、`sway-atomic`、`budgie-atomic`、`cosmic-atomic`、`iot`、`coreos`；
- 检测到 `bootc` 且 `bootc status --json` 报告 `status.booted` 非空（仅安装 `bootc` 包但未从 bootc 引导时仍视为可变 Fedora）。

引擎继续要求默认 XDG 根目录布局；自定义 `XDG_*` 路径由 `install.sh`、`nyxuri/launcher.sh` 与 `validate_xdg_layout()` 在锁与日志前拒绝，见[文件保留契约](file-preservation.md#xdg-根目录边界)。

## 仓库与包管理策略

- **不自动改源**：绝不自动启用 COPR、RPM Fusion、Terra，也不导入第三方签名密钥或修改 DNF 仓库配置；完全使用系统已配置好的 DNF 源。
- **命令路由**：`dnf_command()` 优先选用 `dnf`，缺失时回退 `dnf5`。
  - 已装包查询：`rpm -qa --qf %{NAME}\n` 与 `rpm -q -- <name>`。
  - 安装前可用性预检：`dnf --cacheonly repoquery --available --queryformat %{name}\n <names>`，同时扫描输出诊断避免跳过失效仓库却静默返回 0；缺缓存或源不可用时中止并提示先准备 DNF 缓存。
  - 变更命令：`sudo dnf install -y -- <names>`、`sudo dnf --setopt=clean_requirements_on_remove=False remove -y -- <names>`（防止卸载单个包时连带清理依赖）、`sudo dnf upgrade [-y]`。
  - 搜索与详情：`dnf --cacheonly search -- <keyword>`、`rpm -qi -- <name>`（未装时回退 `dnf --cacheonly info -- <name>`）。
- **FFmpeg 等价处理**：`core_requirements("fedora")` 声明官方仓库包 `ffmpeg-free`；若本机已安装 RPM Fusion 的 `ffmpeg` 包或 PATH 中已有 `ffmpeg`，`DependencyProbe` 与安装前过滤会自动视作满足，不强制冲突安装 `ffmpeg-free`。

## Niri 版本门槛（`>= 26.04`）

仓库默认 `plugins/niri/config.kdl` 使用了 `include`、`recent-windows` 等语法，需要 **Niri `>= 26.04`**：

- Fedora 42 与 Fedora 43 的 Updates 仓库提供 Niri `26.04`，满足要求；
- **Fedora 41 终版仓库停留在 `25.08`**，无法解析默认 Niri 配置。因此 `resolve_requirements()` 在 `VERSION_ID == "41"` 时直接将 `niri` 判为不支持（`supported = false`），阻止在 F41 上误装不兼容配置。
- `nyxuri doctor` 与配置校验通过 `check_niri_config_compat()` 调用 `niri validate -c <rendered-config>` 与 `niri --version` 复核实际可用性。

## 依赖与插件供给总览

包与资源需求由 `nyxuri/system/platform.py` 与各插件 `plugins/*/manifest.toml` 的 `[platforms.fedora]` 声明，不猜测或回退 Arch 包名：

### 核心工具链与 Shell 运行时

- **核心工具链（`core_requirements("fedora")`）**：
  - 官方 RPM（13 项）：`wlsunset`、`fish`、`kitty`、`fastfetch`、`eza`、`ffmpeg-free`（或 `ffmpeg`）、`jq`、`tmux`、`inotify-tools`、`fzf`、`jetbrains-mono-fonts`、`google-noto-sans-cjk-vf-fonts`、`qt6-qtimageformats`。
  - 手动资源（3 项）：`starship`、`cliphist`、`JetBrainsMono Nerd Font`。`mpvpaper` 为可选能力，不在核心必需清单内。
- **Nyxuri Shell 运行时（`shell_runtime_requirements("fedora")`）**：
  - 官方 RPM（6 项）：`qt6-qtdeclarative`、`qt6-qt5compat`、`qt6-qtimageformats`、`qt6-qtwayland`、`jq`、`fontconfig`。
  - 手动资源（4 项）：`qs`（Quickshell）、`matugen`、`Material Symbols Rounded`、`Material Symbols Outlined`。切换前仍走 `preflight_shell()` 离屏 `qs` 探针，调试见 [Shell 开发指南](shell/development.md)。

### 插件分类供给

| 供给方式 | 插件 | 声明内容（`[platforms.fedora]`） |
| --- | --- | --- |
| **纯官方 RPM** | `niri` | `niri`（需 F42/43 更新源 `>= 26.04`） |
| | `fish` | `fish`、`curl`、`tar` |
| | `kitty` | `kitty` |
| | `fastfetch` | `fastfetch` |
| | `theme` | `adw-gtk3-theme` |
| | `xdg-desktop-portal` | `xdg-desktop-portal`、`xdg-desktop-portal-gtk`、`xdg-desktop-portal-gnome`、`gnome-keyring`、`nautilus` |
| **RPM + 手动资源** | `fcitx5-rime` | RPM：`fcitx5`、`fcitx5-gtk3`、`fcitx5-gtk4`、`fcitx5-qt5`、`fcitx5-qt6`、`fcitx5-configtool`、`fcitx5-rime`、`librime-tools`、`librime-lua`；手动：`rime-ice` |
| | `noctalia` | RPM：`python3-gobject`、`python3-cairo`、`gtk3`、`gtk-layer-shell`、`wl-clipboard`；手动：`noctalia`（Noctalia v5） |
| **仅手动资源 / 无包** | `starship` | `packages = []`，`manual = ["starship"]` |
| | `zed` | `packages = []`，`manual = ["zed"]` |
| | `wallpapers`、`laxpud-icons` | `packages = []`（无额外系统包；视频壁纸需用户自备 `mpvpaper`） |
| **明确不支持** | `mango` | `supported = false` |
| | `greeter` | `supported = false`（F41–43 无官方 `noctalia-greeter` RPM，且 Arch 钩子不兼容 Fedora 默认配置与 SELinux） |

`manual` 项在 `on <plugin>` 时经 `DependencyProbe` / `manual_resource_installed()` 校验（命令探针、`fc-list` 精确字族匹配、`rime_ice.schema.yaml`、`adw-gtk3` 主题目录）；任意必需 `manual` 缺失时都会在包安装和部署前中止并明确提示。

## 运行时边界与差异

- **TUI 降级回退**：Fedora 41–43 仓库自带的 `python3-textual` 版本缺少 `nyxuri/tui/` 所需的内联活动区特性（`runtime_problem()` 检查 `textual.content.Content`、`BUILTIN_THEMES` 中的 ANSI 主题与 `OptionList(..., compact=...)`）。不满足时 `python3 -m nyxuri.tui` 打印具体原因并平滑回退到纯标准库行式 CLI，不影响全部动词执行。
- **Greeter 与 SELinux 边界**：Fedora 的 `greetd` 使用 `greetd` 系统用户/组（而非 Ubuntu 的 `_greetd`），`/etc/polkit-1/rules.d` 目录权限为 `0750`（`nyxuri/system/greeter.py:read_root_file()` 已兼容提权只读探测），且系统级写入需要 `restorecon` 重标上下文（`restorecon_paths()`）。在存在经过验证的 Fedora `noctalia-greeter` 打包前，`plugins/greeter/manifest.toml` 将 `[platforms.fedora]` 保持为 `supported = false`。
- **数据声明隔离**：与 Ubuntu 一样，原始 `packages` / `packages_aur` 保留 Arch 声明，`packaging/gen-deps.py` 不读取 `[platforms.fedora]`，详见 [manifest-schema](manifest-schema.md#平台依赖覆盖)。
