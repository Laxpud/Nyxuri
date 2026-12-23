# 多平台环境与桌面仓库重构需求

> 状态：已定稿（2026-12-22，待分阶段实施）  
> 日期：2026-12-22

## 1. 背景与重构动因

当前个人分支 `laxpud` 相对 `upstream/main` 已偏离 168 个文件（`+9,865 / -2,645` 行）。上游 `ech678/NyxNiri` 保持 Arch-first 路线并持续高频重构引擎、TUI 与 Shell，每次全库合并都要在大量引擎文件上反复解冲突，维护成本已经明显高于收益。

同时，个人环境诉求已经超出单纯的 Linux 桌面配置，延伸到了跨操作系统管理、常用软件声明式安装、非标准包治理、个人运维脚本收口以及跨端输入法词库同步。继续把这些东西塞进同一个 Nyxuri fork，只会让边界越来越模糊。

## 2. 需求清单（R1–R7）

- **R1 跨平台个人环境管理**：覆盖 Linux（Arch / Ubuntu / Fedora）、Windows，并预留未来 macOS 接入能力。
- **R2 可分享的 Linux Wayland 桌面配置**：桌面层保持对外公开可分享，陌生人可以按模块安全试用、可逆开关（`on/off`）并干净撤回（Vault 抹白），不混入个人隐私或机器绑定配置。
- **R3 常用软件声明式安装与更新**：跨发行版、跨 OS 声明式管理常用 CLI 与 GUI 软件；针对**发行版包源不对称**（同一软件在 Ubuntu 有原生包、Fedora 没有，或反过来），支持按发行版配置降级链：原生包 → Flatpak / `mise` → `tar`/`AppImage`/脚本。
- **R4 难装/难更软件包统一治理**：统一管理 `tar` 压缩包、`AppImage` 以及官网闭源或非标准软件的安装与更新（与 R3 的发行版降级链配合）。
- **R5 个人运维与工程脚本收口**：更优雅地组织、复用与分发 `manage-dsh`、`setup-linux-starccm`、`antigravity-update` 等脚本，按 OS 与机器角色隔离，抽取共用基础库。
- **R6 雾凇拼音（Rime）配置与个人词库同步**：在 Linux（`fcitx5-rime`）、Windows（小狼毫）与 macOS（鼠须管）三端共享静态配置与固定词条，并支持动态用户词库准实时云同步。
- **R7 持续按需抄上游 Nyxuri 配置**：未来能继续吸收上游的新窗口合成器（如 Umbriel 等）与好用的桌面配方，但不再承担全库引擎 merge 成本。
- **R8 零死锁冷启动（Bootstrap 解耦）**：打破「没有代理上不了 GitHub 下 Clash / `chezmoi` ↔ 订阅 Clash 需要 NAS 的 Sub-Store ↔ 外网访问 NAS 需要 Tailscale ↔ 自动化脚本又在 `chezmoi` 仓里」的循环依赖，保证新机在国内外网、无代理环境下也能单向无环拉起。

## 3. 目标架构与双仓边界（架构一）

采用**双仓分层**架构，并立下两条硬规则：

1. **归属边界**：换个陌生人也能直接用、且只在 Linux Wayland 桌面生效的层归**桌面仓**；跟个人身份、跨 OS 或具体机器/工程环境绑定的内容归**个人仓**。
2. **防冲突铁律**：**同一个文件路径绝不同时被两个工具管理**。跨层微调（如显示器布局、个人快捷键、自启项）统一由个人仓写进 Nyxuri 原生保留的 `__custom__` 槽位。

### 双仓职责

| 维度 | 仓库 1：个人 `dotfiles`（新仓） | 仓库 2：桌面仓（本仓 `Nyxuri` 瘦身硬分叉） |
| --- | --- | --- |
| 核心工具 | `chezmoi` + `mise` + OS 包管理 | 现有 Nyxuri 多发行版引擎 + TUI |
| 覆盖平台 | Linux / Windows / macOS | 仅 Linux Wayland 桌面 |
| 对外定位 | 公开仓 + `age` 加密敏感项（已拍板） | 公开可分享，支持 `on/off` 安全试装与撤回 |
| 上游关系 | 独立演进，仅在 Linux 桌面机调用桌面仓 | 停止全库 merge；`upstream/main` 降级为只读参考源 |

### 交界组件归属

| 组件类别 | 落位 | 说明 |
| --- | --- | --- |
| 桌面壳与合成器（Niri、Umbriel、Noctalia、`laxpud-qt/gtk/icons`、`theme`、`greeter`、`portal`） | 桌面仓 | 保留可逆开关、Vault 抹白与 Form 形态；个人差异写进 `__custom__` |
| 跨平台工具配置（git / ssh / shell / terminal / editor / starship / fastfetch） | 按需拆分 | 含 Linux 美化的插件（如 `fish`、`kitty`、`zed`、`starship`、`fastfetch` 中涉及桌面配色的部分）**保留在桌面仓**对外分享；个人跨 OS 配置归个人仓，本机通过 `__custom__` 叠加或按文件划清归属，避免双管 |
| 雾凇拼音（Rime） | 拆两层 | 框架层（装 `fcitx5-rime`、皮肤、Wayland 环境变量）留桌面仓；配置与词库归个人仓，三端路径自动映射 |
| `tar` / `AppImage` / 闭源包 | 个人仓 | 按下文四级方案声明或收口脚本，不混进桌面插件 |
| 个人运维/工程脚本 | 个人仓 | 按 OS 与机器标签分发（如 `starccm` 仅落 Linux 工程机） |

## 4. 关键技术方案与避坑约定

### Rime 雾凇三层拆分

`chezmoi` 基于 Git，依赖手动触发且没有常驻同步守护进程，不适合承担动态词库的实时云同步；此外直接把二进制 `*.userdb/` 提交进 Git 极易产生不可合并冲突。因此按三层拆分：

1. **雾凇底库（`rime-ice`）**：由 `.chezmoiexternal.toml` 按上游仓库声明拉取与更新，不塞进个人 Git 历史。
2. **静态定制（`*.custom.yaml`、`custom_phrase.txt`）**：由 `chezmoi` 管理，通过模板映射到 Linux / Windows / macOS 各自配置目录。
3. **动态用户词库（`*.userdb`）**：**不直接入 Git**。走 Rime 原生 `sync_dir` 机制（每台设备保留独立 `installation_id`，同步时导出纯文本 `.userdb.txt` 合并，避免二进制冲突）+ 定时/触发任务调用 `rime_dict_manager -s`；`chezmoi` 只负责渲染 `installation.yaml` 与同步定时任务。同步后端取舍：
   - **坚果云（WebDAV）**：不依赖 Tailscale 与代理，任何网络下都能稳定同步几百 KB~几 MB 的 `.userdb.txt`，零网络耦合（推荐作为默认）。
   - **NAS 自建（WebDAV / Syncthing）**：无第三方限制，但纯内网 WebDAV 在外网依赖 Tailscale；若选 Syncthing（开启全局发现/中继），可在未连 Tailscale 时也能同步，连上后自动走直连。

### 零死锁冷启动链（Layer 0 → Layer 4 单向 DAG）

冷启动死锁的根因，是把「联网 / 过墙 / 进内网」耦合进了依赖 GitHub 的 `chezmoi` 层。拆成严格单向的 5 步，且不把关键路径押在随时可能失效或带信任风险的公益 `ghproxy` 镜像上：

1. **Layer 0（打通 NAS，零 GitHub 依赖）**：局域网直连 NAS；外网先通过国内镜像源或直连安装并登录 `tailscale` 打通 NAS（应急备选：在 U 盘或坚果云留一份离线 Clash 安装包）。
2. **Layer 1（NAS 兼任冷启动种子站 Bootstrap Seed）**：在 NAS 上放一个极简静态目录（或轻量反代/镜像），只托管 3 样东西：`clash`/`mihomo` 安装包、`chezmoi` + `age` 单文件静态二进制、Sub-Store 订阅入口（可选：定时镜像一份 `dotfiles` 仓）。连上 NAS 就能装 Clash、拉 Sub-Store，单向打通全网与 GitHub。
3. **Layer 2（解密凭证防锁死）**：公开仓 + `age` 加密时，`age` 私钥必须**独立于仓库之外**保管（密码管理器如 Bitwarden/Vaultwarden、坚果云或离线备份），严禁只放仓库内造成自锁。
4. **Layer 3（个人环境拉起）**：执行 `chezmoi init --apply`，用 `age` 私钥解密私有项，拉起 `mise` 与跨平台软件清单、个人脚本与 Rime 配置。
5. **Layer 4（Linux 桌面层）**：仅 Linux 桌面机按需调用本仓库铺设 Wayland 桌面美化。

### tar / AppImage / 闭源包四级治理

能用声明式工具就少写自维护脚本：

1. **GitHub Release / 单二进制 / 常规 `tar`**：优先放进 `mise.toml`（`github:` / `ubi:` 后端），一条 `mise up` 跨三端更新。
2. **`AppImage`**：交给 `appman` / `AM`，用清单声明并统一处理更新、`.desktop` 与图标。
3. **固定 URL 压缩包**：放进 `.chezmoiexternal.toml`，利用内置刷新周期管理。
4. **官网闭源或特殊安装流程**（如 Antigravity、STAR-CCM+）：保留专用脚本，并入个人脚本工具箱。

#### Flatpak vs `tar` 边界结论（含 Ghostty 1.4.0 实测）

- **Ghostty 1.4.0 根因实测**：即使完全拿掉用户级 Fontconfig（连 `69-flatpak-cjk-prefer.conf` 也不用），Ubuntu 系统自带的 `/etc/fonts/conf.d/69-language-selector-zh-cn.conf` 单独就会在 `zh_CN.UTF-8` 下把 Ghostty 1.4.0 的 `Maple Mono NF CN` 覆盖成 `DejaVu Sans Mono`。另外，`--env=FONTCONFIG_FILE=...` 方案因沙箱内路径隔离未生效，也不如直接管理现有配置简单。
- **因此 `49-maple-mono-locale-guard.conf` 在 Ubuntu 上无论装不装 Flatpak 都是刚需**。把已经验证稳妥的三件套（`49-maple-mono-locale-guard.conf` + `69-flatpak-cjk-prefer.conf` + `flatpak override --user --filesystem=xdg-config/fontconfig:ro`）统一收进 `chezmoi` 管理，就能同时解决 Ghostty 和 Flatpak 字体回退，零额外冲突。
- **不建议将 Flatpak 全部改走 `tar` + 定时更新脚本**：像 FreeCAD、QQ 音乐缺乏稳定自包含直链 `tar` 且依赖系统库，跨发行版容易炸动态库，而且自维护版本探测与缓存刷新成本远高于 Flatpak。
- **锁定 4 档选源决策规则**（替代一刀切的 Flatpak 优先）：
  1. **CLI / 开发工具** → `mise` / `uv tool`（跨三端统一，省去 Ubuntu `yazi.list` 等零散第三方源）；
  2. **有宿主工具链 / 系统服务依赖的 GUI** → **原生官方源 / 发行版包**（`code`、`rustdesk`、`tailscale`、`clash-verge`、`steam-launcher`、`baidunetdisk`、`obsidian`〔Arch 官方 `extra` / Ubuntu 官方 `.deb` / Fedora 官方 `.tar.gz` 或 AppImage，内置应用内自动更新〕）；
  3. **自包含 + 自带自更新（或官方只给 `tar`）的 GUI** → **用户级 `tar` / 官方脚本**（`zen`、`zed`、`antigravity`、`Blender Launcher`、`Nutstore`）；
  4. **其余独立 GUI / 国产闭源软件** → **Flatpak 优先**（中科大镜像 `https://mirrors.ustc.edu.cn/flathub` + `chezmoi` Fontconfig 三件套 + `flatpak-update.timer` 自动更新）。

#### Flatpak 自动更新、代理与 Obsidian CLI 核查

- **自动更新**：Flatpak 应用沙箱内只读、不能自更新，但不需要手工 `flatpak update`——由 `chezmoi` 部署 `systemd --user` 定时器（`flatpak-update.timer` + `flatpak-update.service`，静默执行 `flatpak update -y --noninteractive`），即可在 Niri / Arch / Ubuntu / Fedora 全自动后台更新所有 Flatpak 应用。
- **代理核查**：本机已启用 Clash `Mihomo` TUN 虚拟网卡（L3 路由），Flatpak 沙箱流量透明走内核 TUN，不再受此前 HTTP / Portal 代理传递问题限制。
- **Obsidian Flatpak CLI 核查结论（修正）**：经直接排查 `~/.local/bin/obsidian` 二进制字符串，Obsidian `1.15.1` 已在宿主机侧 `obsidian-cli` 二进制中原生硬编码两条探测路径：`%s/.obsidian-cli.sock` 与 `%s/.flatpak/md.obsidian.Obsidian/xdg-run/.obsidian-cli.sock`，无需放宽 Flatpak `xdg-run` 权限即可实现「宿主机终端 → Obsidian CLI」原生直连。仅反向方向（「Obsidian 内插件 → 调宿主机自定义脚本/外部命令」）仍受沙盒隔离（未授予 `org.freedesktop.Flatpak=talk`）。按个人偏好 Obsidian 仍走非 Flatpak 方案；当外层 Electron Installer 每隔几个月需要大版本更新时，可通过 `chezmoi` 或 `tar` 更新脚本覆盖重装。

### 个人脚本工具箱规范

- 统一由 `chezmoi` 分发到 `~/.local/bin/`（后续视需要加一个薄入口 CLI 或 `justfile`）。
- 把重复逻辑（日志输出、下载与 sha256 校验、OS/发行版探测）抽成共用基础库，避免每个脚本各写一套。
- 用 `.chezmoiignore` 结合 OS / 机器角色标签精准过滤，避免工程或 Linux 专属脚本落到无关机器。

### 抄上游工作流

- 彻底停用 `git merge upstream/main`。
- 需要吸收新合成器或配置时，执行 `git fetch upstream` 后按目录抽抄目标插件（Fork & Trim），再补齐 Ubuntu/Fedora 声明与必要的个人适配，不再碰上游引擎文件。

## 5. 已拍板决策（全部定稿）

- **个人仓底座**：不新建空仓，**直接复用现有 `~/.local/share/chezmoi`（`https://github.com/Laxpud/dotfiles.git`）做增量补齐**——该仓已具备跨平台模板、Nyxuri `__custom__` 覆盖层、`fontconfig` 以及 `manage-dsh` / `manage-nvidia-guard` / `setup-linux-starccm` 三个个人脚本。
- **个人 `dotfiles` 仓可见性**：公开仓 + `age` 加密敏感项。
- **Rime 动态词库同步后端**：确定先选 **坚果云 WebDAV**（零 Tailscale 依赖），同步目录固定为 `~/Nutstore Files/RimeSync`（已实测完成首次同步）；`default.custom.yaml` 首选方案为 **`double_pinyin_flypy`（小鹤双拼）** + `rime_ice` 备选。
- **Windows 端范围**：暂不考虑 Windows 特有软件清单。
- **GUI 选源策略**：采用第 4 节定稿的 **4 档选源决策规则**（CLI 走 `mise`/`uv tool`、宿主/服务依赖走原生官方源、自更新/仅 tar 走用户级 `tar`、其余独立 GUI/国产闭源走 Flatpak + 中科大镜像），替代 Snap 与仅限 Debian/Ubuntu 的 `spark-store`。
- **`wps-office`**：本机为高校教育版（`AK.preload.sw` 机构登录），不切 Flatpak，归原生 `external_manual`。
- **`obsidian`**：不走 Flatpak；按发行版走 Arch 官方 `extra` / Ubuntu 官方 `.deb` / Fedora 官方 `.tar.gz`。注：`.tar.gz` 与本地 `.deb` 一样，**日常 App 更新（功能/UI/核心逻辑）支持应用内自动更新**（每 12 小时检查并提示重启），仅底层 Electron 壳（Installer Version）大版本升级时需每几个月覆盖一次安装包。
- **`zen`**：保留自更新用户级 `tar`（`~/.local/opt/zen`，内置 Mozilla 增量更新，零沙箱限制）。
- **`rustdesk`**：需维持被控端能力 → 锁定**原生包**（Arch AUR / Ubuntu `.deb` / Fedora `.rpm`），不切 Flatpak。
- **`marktext`**：保留，归入 **Flatpak**（`com.github.marktext.marktext`）。
- **Flatpak 自动更新**：由个人 `chezmoi` 仓内置 `systemd --user` 定时任务统一自动更新。
- **主题层边界收敛**：Noctalia `mpv` 动态配色模板已迁回 `Nyxuri`（并清理本机冗余 `__custom__` 副本），光标主题（`breeze_cursors` / `24`）已从 `60-common.conf` 移交 `laxpud-icons` 统一托管。
- **本仓含 Linux 美化的插件**：保留在桌面仓对外分享（如 `fish`、`kitty`、`zed`、`starship`、`fastfetch` 中的美化配置），不强行剥离。
- **NAS 冷启动种子目录**：确认在 NAS 开专用 `bootstrap/` 目录，除已有 Clash 安装包外，补存 `chezmoi` 与 `age` 静态单文件（覆盖 Linux / Windows / macOS）。
- **`age` 私钥保管策略（防丢失 + 防单点死锁）**：推荐 **NAS + 坚果云双备份**——NAS 存主备份（与现有 recovery key 同级，内网受控）；坚果云存**口令二次加密副本**（用 `age -p` 加密私钥本身，或放入密码管理器 / KeePassXC 库），既保证外网裸机在未连 Tailscale/NAS 时也能先解密，又避免云端明文裸奔。
- **排除项**：`codex-remote`（已从本机清理）、`todesk`、`element-desktop`、`krita`、`microsoft-edge-stable`、`chatgpt`（含包装脚本）、`spark-store`、`mihomo-party`、空的 `linuxbrew`；`/opt/xiezuo` 已查实为 `wps-office` 捆绑的金山协作，非独立软件。

## 6. 本机现状盘点与目标迁移清单（Ubuntu 26.04 基线，2026-12-22）

### 6.1 个人自研脚本（严格 4 项）

| 脚本 | 类型 / 作用 | 当前状态 | 建议分发范围（`.chezmoiignore` 标签） |
| --- | --- | --- | --- |
| `antigravity-update` | 闭源 `.tar.gz` 在线/离线更新与图标刷新 | **已在 `Laxpud/dotfiles` 托管** | Linux 桌面（`is_desktop`） |
| `manage-dsh` | Python 标库管理 npm 全局 DSH 内核与 profile 重启 | **已在 `Laxpud/dotfiles` 托管** | 跨 POSIX（Linux / macOS） |
| `manage-nvidia-guard` | Ubuntu `apt` 后检查 NVIDIA 驱动一致性 + GRUB 兜底 | **已在 `Laxpud/dotfiles` 托管** | 仅 Ubuntu + NVIDIA 主机（`has_nvidia_guard`） |
| `setup-linux-starccm` | 扫描 `/opt/Siemens` 生成多版本包装、Niri Java 兼容与 `.sim` MIME | **已在 `Laxpud/dotfiles` 托管** | 仅 Linux 工程机（`has_starccm`） |

> 注：另有 1 项 **Linux 桌面兼容薄包装**：`nutstore-compat`（+ `nutstore-menu.desktop`，`LC_CTYPE=C.UTF-8` 修 Wayland/XWayland 登录页输入）；`chatgpt` 包装已随软件排除；`~/.local/bin/obsidian` 已查实为 Obsidian 官方自带 CLI（`obsidian.json` 中 `"cli": true`）。

### 6.2 目标迁移清单（可直接转写为 Phase 1 的 `packages.toml`）

1. **Flatpak 统一组（Arch / Ubuntu / Fedora 三端通吃，已核对 USTC Flathub 版本）**
   - `com.tencent.WeChat`（4.1.13.29，与本机 `.deb` 一致，顺便沙箱隔离）
   - `com.qq.QQ`（3.2.36-55723，比本机 `.deb` 3.2.33 新）
   - `com.qq.QQmusic`（1.1.8，已在 Flatpak）
   - `cn.feishu.Feishu`（8.4.23，比本机 `.deb` 7.72.23 新）
   - `com.github.marktext.marktext`（0.24.0，已确认保留）
   - `org.mozilla.thunderbird`（162.0，替代 Snap 157.0 且更新）
   - `org.freecad.FreeCAD`、`org.zotero.Zotero`（已在 Flatpak）
2. **不走 Flatpak 的例外（按第 4 节 4 档规则分流）**
   - **原生官方源 / 发行版包（宿主依赖 / 系统服务 / 定制授权版）**：`tailscale`（Layer 0 官方源）、`clash-verge`（Layer 1 NAS 种子站）、`rustdesk`（保被控端系统服务：Arch AUR / Ubuntu `.deb` / Fedora `.rpm`）、`code`（VS Code，避开沙箱终端受限）、`steam-launcher`（官方源更省心）、`baidunetdisk`（唯一 Flathub 缺失的国产包：Arch AUR / Ubuntu `.deb` / Fedora `.rpm`）、`wps-office`（高校教育版 `AK.preload.sw` 机构登录，不切 Flathub 国际版 / WPS 365）、`obsidian`（Arch 官方 `extra` / Ubuntu 官方 `.deb` / Fedora 官方 `.tar.gz`，自带应用内自动更新）、`codex`。
   - **用户级自更新 `tar` / 官方脚本**：`zen`（`~/.local/opt/zen`，内置 Mozilla 增量自更新）、`zed`（官方一键脚本/原生包）、`antigravity`（闭源 `tar` + `antigravity-update`）、`Blender Launcher`（GitHub 便携包）、`Nutstore` 坚果云（非 GNOME 官方 `tar` + `install_core.sh` + `nutstore-compat`）。
3. **CLI 与开发工具链（收归 `mise.toml` + `uv tool` 跨三端）**
   - `gh`、`lazygit`、`starship`、`eza`、`btop`、`yazi`（省掉 Ubuntu `yazi.list`）、`neovim`、`pandoc`、`resvg`、`uv`（+ `mcp-for-blender`、`rich-cli`）。
   - 底层运行环境：`rustup`/`cargo`、`miniforge3`、`tmux`、`chezmoi`。
4. **桌面仓专项（归 Nyxuri 桌面仓）**
   - `niri`、`noctalia`、`noctalia-greeter`、`ghostty`、`darkly`、`fcitx5*`（含 `chinese-addons`/`config-qt`/`frontend-all`/`rime`）、`fish`、`zsh`、`kitty`、`greetd`、`wlsunset`、`udiskie`、`flatpak`。
5. **重型专业 / 系统底层（独立 profile，不默认全装）**
   - `texlive-full`、`/opt/Siemens`（STAR-CCM+）、`virt-manager` + `virtiofsd`、`klatexformula`、`krdp`、`mpv` + `mpv-mpris`、`btrfs-progs`、`arp-scan`、`ipmitool`、`tcpdump`、`inotify-tools`、`build-essential`、`cmake`、`sassc`、`bubblewrap`。
6. **已淘汰 / 不进个人仓清单**
   - `codex-remote`（已本机清理）、`todesk`、`element-desktop`、`krita`、`microsoft-edge-stable`、`chatgpt`（含包装脚本）、`spark-store`、`mihomo-party`、`linuxbrew`。

## 7. 分阶段落地计划

- **Phase 0 盘点与拍板**：已完成（2026-12-22 定稿）。
- **Phase 1 增量补齐现有 `Laxpud/dotfiles`（`~/.local/share/chezmoi`）**：已完成（2026-12-23，已推送 `origin/main`，NAS `bootstrap/` 种子站、`age` 私钥双备份、`mise` 10 个 CLI 工具与 Rime 首次云同步均已在本机验收完成）。
- **Phase 2 桌面仓正式断奶**：已完成（2026-12-22，已更新 [fork-rules.md](../llms-wiki/fork-rules.md) 与 [llms.txt](../llms-wiki/llms.txt)，`upstream` 降级为只读参考源）。
- **Phase 3 桌面仓改名、通用调优升格与跨机验收**：桌面仓改名独立，将通用桌面体验调优（如 `kitty` 字体 / `Ctrl+滚轮`、`niri` 通用规则）升格进主配置并把空 `__custom__` 留给他人，刷新对外分享 README；随后在 Fedora 实机按 NAS `bootstrap/README.txt` 做冷启动与双机 Rime 词库合并演练。
