if test -f /usr/share/cachyos-fish-config/cachyos-config.fish
    source /usr/share/cachyos-fish-config/cachyos-config.fish
end

# Idempotently prepend ~/.local/bin without mutating universal fish_user_paths.
fish_add_path --path --prepend "$HOME/.local/bin"

# ==============================================================================
# Proxy Toolchain (delegates to ~/.config/laxland/scripts/proxy-*.bash)
# ==============================================================================
function proxy --description 'Manage proxy settings and check connectivity'
    set -l action status
    if test (count $argv) -gt 0
        set action "$argv[1]"
        set -e argv[1]
    end
    set -l script_dir "$HOME/.config/laxland/scripts"
    switch "$action"
        case on
            set -l script "$script_dir/proxy-env.bash"
            if not test -f "$script"
                printf 'Missing proxy helper script: %s\n' "$script" >&2
                return 1
            end
            set -l args $argv
            if test (count $args) -eq 0; and set -q PROXY_ADDR; and test -n "$PROXY_ADDR"
                set args "$PROXY_ADDR"
            end
            set -l entries (command bash "$script" $args)
            set -l result $status
            if test $result -ne 0
                return $result
            end
            for entry in $entries
                set -l pair (string split --max 1 '=' -- "$entry")
                set -gx "$pair[1]" "$pair[2]"
            end
            printf 'Proxy enabled: %s\n' "$http_proxy"
        case off
            if test (count $argv) -ne 0
                printf 'Usage: proxy off\n' >&2
                return 2
            end
            # Clear proxy endpoints only; keep bypass rules and shadow universal values locally.
            for name in http_proxy https_proxy all_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY
                set --erase --global "$name"
                if set --query --universal "$name"
                    set -gx "$name" ''
                end
            end
            printf 'Proxy disabled. Bypass rules preserved.\n'
        case status
            set -l script "$script_dir/proxy-status.bash"
            if not test -f "$script"
                printf 'Missing proxy helper script: %s\n' "$script" >&2
                return 1
            end
            command bash "$script" $argv
        case '*'
            printf 'Usage: proxy {on|off|status} [options]\n' >&2
            return 2
    end
end

function proxy_on --description 'Alias for proxy on'
    proxy on $argv
end

function proxy_off --description 'Alias for proxy off'
    proxy off $argv
end

function proxy_status --description 'Alias for proxy status'
    proxy status $argv
end

complete -c proxy -f -n '__fish_use_subcommand' -a 'on off status'
complete -c proxy -f -n '__fish_seen_subcommand_from status' -l no-check -d 'Show variables without network checks'
complete -c proxy -f -n '__fish_seen_subcommand_from status' -l ip -d 'Also query the public IP'

# ==============================================================================
# Generic Shell UX Helpers
# ==============================================================================
function y --description 'Open Yazi and follow its final directory'
    if not command -q yazi
        printf 'yazi is not installed.\n' >&2
        return 127
    end
    set -l tmp (command mktemp -t yazi-cwd.XXXXXX)
    or return
    command yazi $argv --cwd-file="$tmp"
    set -l result $status
    set -l cwd
    read --null -l cwd < "$tmp"
    command rm -f -- "$tmp"
    if test $result -eq 0; and test -n "$cwd"; and test "$cwd" != "$PWD"; and test -d "$cwd"
        builtin cd -- "$cwd"
        or return
    end
    return $result
end

function ll --wraps ls --description 'List all entries with details'
    ls -alF $argv
end

function la --wraps ls --description 'List entries including hidden files'
    ls -A $argv
end

function l --wraps ls --description 'List entries in columns'
    if command -q eza
        ls -GF $argv
    else
        ls -CF $argv
    end
end

# ==============================================================================
# Laxland TUI Cheatsheet 助手 (唯一指令: laxhelp)
# ==============================================================================
function laxhelp --description "Laxland Cheatsheet速查手册"
    set -l section ""
    if test (count $argv) -gt 0
        if test "$argv[1]" = "--section" -a (count $argv) -ge 2
            set section $argv[2]
        else
            set section $argv[1]
        end
    end

    switch "$section"
        case header
            echo ""
            set_color -o cyan; echo "  ── Laxland Dotfiles 终端与桌面速查手册 ──"; set_color normal
            echo ""
            return
        case cli
            set_color -o magenta; echo "  Laxland CLI & 配置快照"; set_color normal
            set_color -o yellow; echo -n "    laxland                  "; set_color green; echo "-> 打开控制面板主菜单"; set_color normal
            set_color -o yellow; echo -n "    laxland install config   "; set_color green; echo "-> 只部署配置，不安装依赖或壁纸"; set_color normal
            set_color -o yellow; echo -n "    laxland update           "; set_color green; echo "-> 更新源码并选择是否部署配置"; set_color normal
            set_color -o yellow; echo -n "    laxland doctor           "; set_color green; echo "-> 插件状态校验与系统体检"; set_color normal
            set_color -o yellow; echo -n "    laxland list [插件]      "; set_color green; echo "-> 查看所有插件及其开关状态"; set_color normal
            set_color -o yellow; echo -n "    laxland on / off <插件>  "; set_color green; echo "-> 启用或禁用指定插件（支持 Vault 无损撤回）"; set_color normal
            set_color -o yellow; echo -n "    laxland use <插件> <形态> "; set_color green; echo "-> 切换插件形态（如 kitty transparent）"; set_color normal
            set_color -o yellow; echo -n "    laxland deps core        "; set_color green; echo "-> 检查与安装核心依赖"; set_color normal
            set_color -o yellow; echo -n "    laxland snapshot [备注]  "; set_color green; echo "-> 创建配置快照"; set_color normal
            set_color -o yellow; echo -n "    laxland snapshot list    "; set_color green; echo "-> 查看所有历史配置快照"; set_color normal
            set_color -o yellow; echo -n "    laxland snapshot delete  "; set_color green; echo "-> 选择并删除一个或多个快照"; set_color normal
            set_color -o yellow; echo -n "    laxland rollback [序号]  "; set_color green; echo "-> 恢复历史配置快照"; set_color normal
            set_color -o yellow; echo -n "    laxland theme status     "; set_color green; echo "-> 查看当前深浅主题状态"; set_color normal
            return
        case proxy
            set_color -o magenta; echo "  网络代理控制"; set_color normal
            set_color -o yellow; echo -n "    proxy on [端口|host:port] "; set_color green; echo "-> 开启代理 (默认 127.0.0.1:7890，Starship 实时显示)"; set_color normal
            set_color -o yellow; echo -n "    proxy off                 "; set_color green; echo "-> 关闭代理 (清除代理变量，保留绕过名单)"; set_color normal
            set_color -o yellow; echo -n "    proxy status [--no-check] "; set_color green; echo "-> 检查代理环境与连通性 (--ip 同时查询公网 IP)"; set_color normal
            set_color -o yellow; echo -n "    proxy_on / _off / _status "; set_color green; echo "-> 兼容别名，直接转发到 proxy 子命令"; set_color normal
            return
        case pkg
            set_color -o magenta; echo "  包管理与清理"; set_color normal
            set_color -o yellow; echo -n "    up / update              "; set_color green; echo "-> 运行系统与软件包一键全量更新"; set_color normal
            set_color -o yellow; echo -n "    in [包名]                "; set_color green; echo "-> 安装软件包 (无参时自动开启 se 模糊搜索)"; set_color normal
            set_color -o yellow; echo -n "    se [关键字]              "; set_color green; echo "-> 模糊搜索软件包 (支持 aur/pac 前缀) 并 fzf 交互安装"; set_color normal
            set_color -o yellow; echo -n "    un [关键字]              "; set_color green; echo "-> 模糊搜索已安装包并 fzf 交互卸载"; set_color normal
            set_color -o yellow; echo -n "    clean [-n]               "; set_color green; echo "-> 扫描并清理缓存与日志，-n 只预览"; set_color normal
            return
        case keys bind keybindings
            set_color -o magenta; echo "  桌面核心快捷键 (Niri / Umbriel / Mango 统一)"; set_color normal
            set_color -o blue; echo -n "    Mod + Return             "; set_color green; echo "-> 启动 Kitty 终端"; set_color normal
            set_color -o blue; echo -n "    Mod + R / Mod + E        "; set_color green; echo "-> 启动 Noctalia Launcher / Nautilus"; set_color normal
            set_color -o blue; echo -n "    Mod + Q / Mod+Shift+Q    "; set_color green; echo "-> 关闭当前窗口 (防连杀) / 退出桌面会话"; set_color normal
            set_color -o blue; echo -n "    Mod + 方向               "; set_color green; echo "-> 切换焦点 (Niri/Umbriel 智能跨屏跨区)"; set_color normal
            set_color -o blue; echo -n "    Mod + Shift + 方向       "; set_color green; echo "-> 携带当前窗口移动 (智能跨屏/跨区)"; set_color normal
            set_color -o blue; echo -n "    Mod + Ctrl + 方向        "; set_color green; echo "-> 屏内精准微调/交换 (绝不跨屏)"; set_color normal
            set_color -o blue; echo -n "    Mod + Shift+Ctrl + 方向  "; set_color green; echo "-> 强制甩到相邻显示器"; set_color normal
            set_color -o blue; echo -n "    Mod + C                  "; set_color green; echo "-> 居中当前窗口 / 列"; set_color normal
            set_color -o blue; echo -n "    Mod + 1..9 / Shift+1..9  "; set_color green; echo "-> 切换工作区 / 携带窗口到工作区"; set_color normal
            set_color -o blue; echo -n "    Mod + Tab                "; set_color green; echo "-> 切换工作区概览 (Overview)"; set_color normal
            set_color -o blue; echo -n "    Mod + Space              "; set_color green; echo "-> 切换预设列宽比例"; set_color normal
            set_color -o blue; echo -n "    Mod + T / Shift+T        "; set_color green; echo "-> 切换浮动平铺 / 浮动层焦点穿透"; set_color normal
            set_color -o blue; echo -n "    Mod + G / Mod + , .      "; set_color green; echo "-> 标签页列模式 / 合并或拆出窗口到左/右列"; set_color normal
            set_color -o blue; echo -n "    Mod + F / Shift+F        "; set_color green; echo "-> 最大化窗口 / 全屏窗口"; set_color normal
            set_color -o blue; echo -n "    Mod + W / Ctrl+W         "; set_color green; echo "-> 壁纸选择器 (静态+动态) / 随机换壁纸"; set_color normal
            set_color -o blue; echo -n "    Mod + N                  "; set_color green; echo "-> 切换护眼暖色温模式"; set_color normal
            set_color -o blue; echo -n "    Mod + ~                  "; set_color green; echo "-> 切换 Kitty Scratchpad 浮动终端"; set_color normal
            set_color -o blue; echo -n "    Mod + A / Mod + 鼠标前侧键 "; set_color green; echo "-> 呼出 Orbit 矢量星环启动器"; set_color normal
            set_color -o blue; echo -n "    Alt + E                  "; set_color green; echo "-> 划词翻译 (在指针下方弹出译文浮窗)"; set_color normal
            set_color -o blue; echo -n "    Mod + L                  "; set_color green; echo "-> 锁定屏幕 (Noctalia Lock)"; set_color normal
            set_color -o blue; echo -n "    Mod + Shift + S / Print  "; set_color green; echo "-> 区域截图 (冻结框选标注)"; set_color normal
            set_color -o blue; echo -n "    Mod + Ctrl + S / Ctrl+Print "; set_color green; echo "-> 全屏截图并直接复制剪贴板"; set_color normal
            set_color -o blue; echo -n "    Alt + Print              "; set_color green; echo "-> 当前窗口截图"; set_color normal
            set_color -o blue; echo -n "    Mod + Esc                "; set_color green; echo "-> 切换快捷键抑制状态"; set_color normal
            set_color -o blue; echo -n "    Mod + Shift + R          "; set_color green; echo "-> 重载桌面配置"; set_color normal
            set_color -o blue; echo -n "    Mod + Slash (/)          "; set_color green; echo "-> 显示原生按键覆盖层"; set_color normal
            return
        case shell
            set_color -o magenta; echo "  终端补全、文件导航与 fzf"; set_color normal
            set_color -o blue; echo -n "    Tab                      "; set_color green; echo "-> 采纳补全 / 触发列表补全"; set_color normal
            set_color -o blue; echo -n "    Ctrl + R                 "; set_color green; echo "-> fzf 模糊搜索历史命令"; set_color normal
            set_color -o blue; echo -n "    Ctrl + Alt + F           "; set_color green; echo "-> fzf 模糊查找文件 (自动适配 bat/batcat/cat)"; set_color normal
            set_color -o blue; echo -n "    Ctrl + Alt + L / S       "; set_color green; echo "-> fzf 浏览 Git Log / Status"; set_color normal
            set_color -o blue; echo -n "    ll / la / l              "; set_color green; echo "-> 目录列表简写 (自动兼容 eza 与 ls)"; set_color normal
            set_color -o blue; echo -n "    y                        "; set_color green; echo "-> 启动 Yazi 并在退出时跟随目标目录"; set_color normal
            return
    end

    if test -n "$section"
        laxhelp header
        for sec in cli proxy pkg keys shell
            laxhelp --section $sec
            echo ""
        end
        return
    end

    # Interactive TUI mode (when fzf is present & in interactive shell)
    if command -v fzf &>/dev/null; and status is-interactive
        set -l choices \
            "1. cli    Laxland CLI & 配置快照" \
            "2. proxy  网络代理控制 (Proxy)" \
            "3. pkg    包管理与缓存清理" \
            "4. keys   桌面核心快捷键" \
            "5. shell  终端自动补全与 fzf 导航" \
            "6. all    显示全量手册 (Full Cheatsheet)"

        set -l selection (printf '%s\n' $choices | fzf \
            --prompt="laxhelp > " \
            --header="指令: laxhelp | [↑/↓] 移动 | [Enter] 选定 | [Esc] 退出" \
            --preview-window="right:65%:wrap" \
            --preview="fish -c 'laxhelp --section {2}'"
        )
        if test -n "$selection"
            set -l fields (string split -n ' ' -- $selection)
            laxhelp --section $fields[2]
        end
    else
        laxhelp --section all
    end
end

if status is-interactive
    # No greeting
    set fish_greeting

    # Cross-distro fzf.fish file preview fallback (preserve any user-set command).
    if not set -q fzf_preview_file_cmd
        if command -q bat
            set -g fzf_preview_file_cmd bat --style=numbers --color=always
        else if command -q batcat
            set -g fzf_preview_file_cmd batcat --style=numbers --color=always
        else
            set -g fzf_preview_file_cmd cat -n
        end
    end

    # Tab 智能自动补全：优先采纳灰色历史建议，无建议时触发 Tab 列表补全
    # 注：必须用 commandline --showing-suggestion 判断，不能用 -f accept-autosuggestion
    # （后者只是把动作塞进队列并恒返回 true，会导致 else 分支永不执行、文件补全失效）
    function custom_tab_complete
        if commandline --showing-suggestion
            commandline -f accept-autosuggestion
        else
            commandline -f complete
        end
    end

    function fish_user_key_bindings
        # 绑定 Tab 键
        bind \t custom_tab_complete
        # Ctrl+V 粘贴系统剪贴板（fzf.fish 默认把 Ctrl+V 占用为变量搜索，此处覆盖回粘贴；
        # fish_user_key_bindings 在插件绑定之后执行，覆盖是时序保证的）
        bind \cv fish_clipboard_paste
        bind -M insert \cv fish_clipboard_paste
    end

    # Use starship prompt (Disable in pure TTY to avoid Nerd Font square boxes)
    if test "$TERM" != "linux"; and command -v starship &>/dev/null
        starship init fish | source
    end

    # Aliases
    alias clear "printf '\033[2J\033[3J\033[1;1H'" # fix: kitty doesn't clear scrollback properly
    alias celar "printf '\033[2J\033[3J\033[1;1H'"
    alias claer "printf '\033[2J\033[3J\033[1;1H'"

    function up --description "一键系统与软件包更新"
        laxland pkg upgrade $argv
    end
    alias update='up'

    function in --description "智能安装软件包 (支持包名或交互搜索)"
        if test (count $argv) -eq 0
            se
        else
            laxland pkg install $argv
        end
    end

    alias clean='laxland clean'

    # se：模糊搜索软件包 (支持 aur <kw> / pac <kw> 前缀) 并用 fzf 交互安装 (无 fzf 时自动降级)
    function se --description "Fuzzy search & install packages (aur/pac prefix)"
        if not command -v fzf &>/dev/null
            laxland pkg search $argv
            return
        end

        # 构建 fzf 选项与搜索预填
        set -l fzf_query ""
        if test (count $argv) -gt 0
            set fzf_query "$argv"
        end

        set -l preview_cmd "laxland pkg info {2}"

        set -l header_str "aur <kw> → AUR | pac <kw> → repo | [Tab] multi-select"

        set -l pkgs (laxland pkg search "$fzf_query" | fzf --multi --disabled --prompt='search > ' \
            --header="$header_str" \
            --query="$fzf_query" \
            --bind 'change:reload(laxland pkg search {q})' \
            --preview "$preview_cmd" --preview-window 'right:60%:wrap')

        if test -n "$pkgs"
            set -l clean_pkgs
            for p in $pkgs
                set -l name (string replace -r '^\[.*?\]\s+' '' -- $p)
                if string match -q -r '^\[AUR\]' -- $p
                    set -a clean_pkgs "aur/$name"
                else
                    set -a clean_pkgs "repo/$name"
                end
            end
            if test -n "$clean_pkgs"
                in $clean_pkgs
            end
        end
    end

    # un：模糊搜索已安装的包并用 fzf 交互卸载 (无 fzf 时自动降级)
    function un --description "Fuzzy search & remove installed packages"
        if not command -v fzf &>/dev/null
            set_color yellow; echo "[!] fzf not found, falling back to installed list"; set_color normal
            laxland pkg installed $argv
            return
        end

        set -l fzf_query ""
        if test (count $argv) -gt 0
            set fzf_query "$argv"
        end

        set -l pkgs (laxland pkg installed | fzf --multi --prompt='remove > ' \
            --header='[Tab] multi-select | [Enter] remove | [Esc] cancel' \
            --query="$fzf_query" \
            --preview 'laxland pkg info {1}' --preview-window 'right:60%:wrap')

        if test -n "$pkgs"
            laxland pkg remove $pkgs
        end
    end

    if command -v eza &>/dev/null
        if test "$TERM" != "linux"
            alias ls 'eza --icons=auto'
        else
            alias ls 'eza'
        end
    end
end
