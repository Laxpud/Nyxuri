# Ubuntu 兼容

> 本页说明 Ubuntu 的依赖供应、安装边界与会话限制，以 `nyxuri/system/platform.py`、`nyxuri/system/pkg.py` 与 `plugins/*/manifest.toml` 为准；进度只在 [ROADMAP](../ROADMAP.md#u1-ubuntu-2604-兼容) 维护。

## 支持边界

当前适配基线为 Ubuntu 26.04，源码入口沿用 `nyxuri/launcher.sh`，Python 需 3.11+。其他 Ubuntu 官方风味（`kubuntu` / `xubuntu` / `lubuntu` / `ubuntustudio`）或 `ID_LIKE` 含 `ubuntu` 的衍生发行版会识别为 `ubuntu` 后端，但不代表其软件源、运行时版本与桌面行为均已验收。原有 Arch/CachyOS 声明与 `packaging/` AUR 打包流程不受影响。

- **平台识别与包后端**：`current_platform()` 读取 `/etc/os-release`，不根据 PATH 里偶然出现的 `pacman` 误判发行版。Ubuntu 使用 `apt-get`、`apt-cache policy` 和 `dpkg-query`。
- **仓库策略**：安装前通过 `apt-cache policy` 核对候选版本并检查本机 `dpkg-query` 状态；绝不自动添加 PPA、导入密钥、刷新索引、执行外部安装脚本或编译源码。源索引不可用时报错中止，请先准备软件源。
- **包操作范围**：`nyxuri pkg upgrade` 执行 `sudo apt-get upgrade`；`remove` 执行 `sudo apt-get remove`（保留配置，不附带 `autoremove`、`purge` 或发行版升级）。
- **严格映射不猜名**：`on <plugin>`、插件详情与 `deps` 共用 `resolve_requirements()`。未声明 `[platforms.ubuntu]` 的配置插件不会退回 Arch 包名；`manual` 依赖由探针检测存在性，不会交给 `apt-get` 安装。
- **生命周期不变**：`off` 仍只停用配置并保留软件包；原子部署、Dunder、Vault 与快照契约不变。

引擎只支持默认 XDG 根目录布局；自定义 `XDG_CONFIG_HOME`、`XDG_CACHE_HOME`、`XDG_DATA_HOME` 或 `XDG_STATE_HOME` 会在写入前被 `install.sh`、`nyxuri/launcher.sh` 与 `validate_xdg_layout()` 明确拒绝，详见[文件保留契约](file-preservation.md#xdg-根目录边界)。

## 安装与运行时

在源码目录中通过自身入口运行，避免命中旧版用户级启动器：

```bash
bash nyxuri/launcher.sh list niri
bash nyxuri/launcher.sh pkg search repo kitty
bash nyxuri/launcher.sh pkg info kitty
bash nyxuri/launcher.sh on kitty
```

`on <plugin>` 会在部署前校验整个依赖闭包与所需软件源/手动资源：缺失包由 `apt-get` 补齐；若 `manual` 资源或插件自身不被支持（`supply_blocked()`），命令在包安装和文件部署前直接中止。插件部署完成后再运行 `post_install` 钩子并写入 `state.json`；若钩子失败，文件保留且状态已落账，命令返回非零并报告 `hook-failed`，再次启用或修好环境后可重新运行。

`install config` 仅部署配置，要求用户自行准备运行时。`install full` 在 Ubuntu 安装 `core_requirements("ubuntu")` 与所选受支持插件的依赖；非交互模式默认只选择当前首选合成器和受支持的默认插件（不含可选插件与 `greeter`）。核心工具链中的必需手动资源缺失时中止后续部署。

- **核心工具链（`core_requirements("ubuntu")`）**：
  - APT 包（15 项）：`wlsunset`、`fish`、`starship`、`kitty`、`fastfetch`、`eza`、`ffmpeg`、`jq`、`tmux`、`inotify-tools`、`fzf`、`fonts-jetbrains-mono`、`fonts-noto-cjk`、`qt6-image-formats-plugins`、`cliphist`。
  - 手动资源：`JetBrainsMono Nerd Font`（`fc-list` 按字族名精确匹配，普通 JetBrains Mono 不能替代）。`mpvpaper` 不在 Ubuntu 必需工具链中。
- **Nyxuri Shell 运行时（`shell_runtime_requirements("ubuntu")`）**：
  - APT 包：`quickshell`、`matugen`、`jq`、`qml6-module-qtquick-controls`、`qml6-module-qtquick-effects`、`qml6-module-qtquick-layouts`、`qml6-module-qtcore`、`qml6-module-qt-labs-folderlistmodel`、`qml6-module-qt5compat-graphicaleffects`。Qt 共享库不能替代 QML 插件；Noctalia v5 与旧版 Quickshell Noctalia Shell 是不同运行时，自研 Shell 仍需单独的 Quickshell。
  - 手动资源：`Material Symbols Rounded` 与 `Material Symbols Outlined` 两个字族（旧 `Material Icons` 不能替代；字体需能被 Fontconfig 识别）。
  - 切换预检：`preflight_shell()` 会在切换前启动隔离的离屏 `qs` 探针导入 `shell/` 所需全部 QML 模块，失败时保留当前 Shell 并打印具体缺失。调试与容器验证见 [Shell 开发指南](shell/development.md)。
- **TUI 运行时回退**：若本机缺少 Textual 或版本不满足 `nyxuri/tui/__init__.py:runtime_problem()` 所需的 `Content` / `BUILTIN_THEMES` / `OptionList(..., compact=...)`，`python3 -m nyxuri.tui` 会打印原因并自动回退到纯标准库行式 CLI。

## 插件供给与特殊适配

各插件的包名、手动资源与支持声明以 `plugins/*/manifest.toml` 的 `[platforms.ubuntu]` 为准：

- **额外 APT 来源与手动插件**：`niri`、`noctalia`、Quickshell 等需用户预先配置兼容 APT 来源；`zed` 声明 `manual = ["zed"]`；`theme` 在 Ubuntu 上声明 `packages = []`、`manual = ["adw-gtk3"]`（检测 `/usr/share/themes`、`~/.local/share/themes` 或 `~/.themes` 下的 `adw-gtk3` / `adw-gtk3-dark`）；`mango` 声明 `supported = false`；`wallpapers` 与 `laxpud-icons` 无额外系统包依赖。
- **Noctalia 与 Orbit**：附带的 Orbit 使用 GTK3 `draw` 信号绘制 Cairo 内容，Ubuntu 将 `python3-cairo` 与 GI 转换器 `python3-gi-cairo` 分包，因此 `plugins/noctalia/manifest.toml` 同时声明两者与 `gir1.2-gtklayershell-0.1`、`python3-gi`、`wl-clipboard`。`hooks/render-gtk` 与 `hooks/remove-gtk-css` 通过 `~/.local/state/nyxuri/noctalia-gtk-css.json` 校验归属，拒绝覆盖用户自写 GTK CSS。
- **Fish**：`plugins/fish/manifest.toml` 显式声明 `fish`、`curl`、`tar`，供 Fisher 钩子离线部署后自足运行。

### Greeter

`nyxuri on greeter` 使用已配置 APT 源提供的 `greetd` 与 `noctalia-greeter`（Ubuntu 26.04 的 Noctalia 源需包含 `resolute-backports/` 以满足 wlroots 运行库）。与 Arch 不同，Ubuntu 包由系统自己持有 `/etc/greetd/noctalia-greeter.toml` 与 `_greetd` 用户：

- 启用前由 `nyxuri/system/greeter.py:ubuntu_greeter_error()` 与 `plugins/greeter/hooks/ubuntu_greeter.py` 校验 `noctalia-greeter.toml`（命令指向 `/usr/bin/noctalia-greeter-session`、用户为非特权 `_greetd`）、可执行权限以及 `systemctl show greetd --property=ExecStart` 的有效启动参数；布局不一致时拒绝切换。
- `activate` 只修改下次启动的显示管理器（不停止当前会话），把原选择记录在 `/etc/greetd/nyxuri-display-manager`，并安装仅允许本地活动会话中 `sudo` 组成员免密同步外观的 polkit 规则。
- `nyxuri off greeter` 恢复原显示管理器和原 polkit 规则（如存在），保留软件包、包内 TOML 与 `/var/lib/noctalia-greeter` 数据；恢复记录缺失或受损时拒绝猜测。
- 安装前已在运行的 Noctalia 需重启或重新登录后再运行 `noctalia msg greeter-sync`；开启 `shell.greeter_sync.auto_sync = true` 后外观变更会自动同步。

## Niri 会话行为与限制

- **Portal 路由与退休迁移**：`xdg-desktop-portal`（`morphology = "merge"`）向 `~/.config/xdg-desktop-portal/` 部署 `niri-portals.conf` 与 `mango-portals.conf`。不再部署通用 `portals.conf`；`hooks/retire-global` 只在旧 `portals.conf` 的 SHA-256 与 `state.json` 记录的旧默认版本一致时才清理，个人修改或未知 `portals.conf` 原样保留。Niri 默认模板启动后通过 `spawn-at-startup` 异步拉起 `xdg-desktop-portal-gtk.service`。
- **Niri 26.04 截图限制**：该版本未实现 GNOME portal 的 `InteractiveScreenshot`，`interactive=true` 会失败；portal 全屏截图只支持单输出，双屏请用 Niri 自身截图快捷键。此外，当默认 `screenshot-path`（`~/Pictures/Screenshots/...`）被 `nyxuri/deploy/templates.py` 渲染且部署完成时，引擎会显式创建本地化图片目录下的 `Screenshots` 目录，避免 Niri 26.04 portal 分支因父目录缺失写入失败；该目录视为用户数据，不入账本也不随 `off` 删除。自研 Shell 的其他限制见 [Shell 已知问题](shell/known-issues.md)。

## Fcitx 配置与旧布局迁移

`fcitx5-rime` 将配置以 `morphology = "merge"` 部署到 `~/.config/fcitx5`（`[platforms.ubuntu]` 包含 `fcitx5-frontend-gtk3/4`、`fcitx5-frontend-qt5/6`、`fcitx5-config-qt`、`fcitx5-rime` 及 `manual = ["rime-ice"]`），`preserve` 保护 `conf/classicui.conf` 与 `profile`。

- **钩子自治**：`hooks/activate` 仅在文件不存在时将 `nyxmellow` 皮肤模板与初始 `rime/default.custom.yaml` 写入 `~/.local/share/fcitx5/`，并在 `~/.local/state/nyxuri/fcitx5-rime.owned` 记录受管哈希；`hooks/deactivate` 仅清理未改动且匹配该标记的文件，保留用户词库、方案历史和自改皮肤。
- **旧布局迁移**：仅当 `state.json` 明确记录 `fcitx5-rime` 为 `enabled` 时，`hooks/activate` 才以 `0o600` 权限从旧 `~/.config/fcitx5-rime` 复制 `profile` 与 `conf/classicui.conf` 到 `~/.config/fcitx5/`；若目标已存在不同内容则保留双方并提示，无账本记录的旧目录不自动认领。
- **会话环境变量**：Niri 默认模板在 `environment` 块中设置 `GTK_IM_MODULE "fcitx"`，仅作用于 Niri 启动的进程，不修改全局 systemd 或 GNOME 会话配置。

## 数据声明与维护

平台字段契约见 [manifest-schema](manifest-schema.md#平台依赖覆盖)。`ModuleManifest` 的原始 `packages` / `packages_aur` 始终保留 Arch 声明；只有运行时消费者调用 `resolve_requirements()` 按当前平台解析，`packaging/gen-deps.py` 继续只读顶层字段，不混入 Debian 包名。
