"""Install and update orchestration with pre-flight checks."""

import shutil
import subprocess
import sys
from typing import List, Optional

from nyxuri.system.compositors import COMPOSITORS, detect_preferred_wm
from nyxuri.system.env import get_env, log_msg
from nyxuri.deploy import (
    config_item_dest,
    config_item_src,
    discover_config_items,
    discover_manifest_apps,
    render_completion_screen,
    run_user_hooks,
)
from nyxuri.deploy.deploy import (
    sync_gateway_scripts as _sync_gateway_scripts,
    wallpapers_pack_present,
)
from nyxuri.system.platform import current_platform, resolve_requirements, unsupported_platform_reason
from nyxuri.system.pkg import get_missing_deps, install_selected_deps, plugin_package_installer
from nyxuri.deploy import catalog, engine
from nyxuri.system.i18n import msg
from nyxuri.system import ask
from nyxuri.system.ask import Menu, MenuItem, prompt_confirm
from nyxuri.ui.tui import format_steps
from nyxuri.ui.menus import install_candidates, run_master_component_menu
from nyxuri.state import store
from nyxuri.state.backup import backup_configs

def _phase_preflight_check(
    mode: str,
    chosen_configs: List[str],
    do_wallpapers: bool,
    do_backup: bool,
) -> None:
    """Pre-flight checklist & upfront sudo access validation."""
    needs_sudo = mode == "full"

    print(msg("preflight_express_summary"))
    print(msg("preflight_comp_config", len(chosen_configs)))
    if do_wallpapers:
        print(msg("preflight_comp_assets"))
    if mode == "full":
        print(msg("preflight_comp_deps"))
    if do_backup:
        print(msg("preflight_comp_backup"))

    # On other hosts the native package check must finish before any sudo prompt.
    if needs_sudo and current_platform() == "arch":
        sys.stdout.write(msg("preflight_sudo_prompt") + "\n")
        sys.stdout.flush()
        if not ask.owns_tty():
            if not ask.ensure_sudo():
                print(msg("err_sudo_aborted"))
                sys.exit(1)
        else:
            try:
                res = subprocess.run(["sudo", "-n", "/bin/sh", "-c", ":"], check=False)
                if res.returncode != 0:
                    if sys.stdin.isatty():
                        res = subprocess.run(["sudo", "-v"], check=False)
                    else:
                        res = subprocess.run(["sudo", "-n", "-v"], check=False)
            except FileNotFoundError:
                print(msg("err_sudo_missing"), file=sys.stderr)
                sys.exit(1)
            if res.returncode != 0:
                print(msg("err_sudo_aborted"))
                sys.exit(1)
        log_msg("INFO", "Sudo access verified upfront during pre-flight.")


def _finish_successful_deploy(mode: str, **completion_args) -> None:
    """Run user hooks once, then render the matching completion screen."""
    completion_args["hook_diagnostics"] = run_user_hooks()
    render_completion_screen(mode, **completion_args)


def install_configs_workflow(mode: str = "full") -> bool:
    """Full execution pipeline for dotfiles, dependencies, wallpapers, and hooks."""
    store.read_state()
    if mode == "full" and current_platform() == "unsupported":
        print(msg("distro_unsupported", unsupported_platform_reason()), file=sys.stderr)
        return False
    if sys.stdin.isatty():
        chosen_dict = run_master_component_menu(is_update=False, mode=mode)
        if not chosen_dict:
            print(msg("install_cancelled"))
            return True

        chosen_configs = chosen_dict["configs"]
        do_wallpapers = chosen_dict["wallpapers"]
        do_backup = chosen_dict["backup"]

        if not chosen_configs and not do_wallpapers:
            print(msg("install_cancelled"))
            return True
    else:
        manifests = dict(discover_manifest_apps())
        all_items = install_candidates(manifests, files_only=True)
        preferred_wm = detect_preferred_wm()
        chosen_configs = [
            item for item in all_items
            if (item not in COMPOSITORS or item == preferred_wm)
            and (mode == "config" or resolve_requirements(manifests[item]).supported)
        ]
        do_wallpapers = not wallpapers_pack_present()
        do_backup = False

    # Safety: ensure at most one WM is selected
    selected_wms = [c for c in chosen_configs if c in COMPOSITORS]
    if len(selected_wms) > 1:
        preferred = detect_preferred_wm()
        chosen_wm = preferred if preferred in selected_wms else selected_wms[0]
        chosen_configs = [c for c in chosen_configs if c not in COMPOSITORS or c == chosen_wm]

    _phase_preflight_check(mode, chosen_configs, do_wallpapers, do_backup)

    # Step counting
    steps = 1
    if mode == "full":
        steps += 1  # deps
    steps += 1  # component deployment
    cur_step = 0

    # 1. Deps
    if mode == "full":
        cur_step += 1
        print(msg("install_step_deps", f"{cur_step}/{steps}"))
        missing = get_missing_deps()
        if missing and not install_selected_deps(missing):
            return False

    # 2. Deploy plugins (single activation pipeline)
    cur_step += 1
    print(msg("install_step_configs", f"{cur_step}/{steps}"))
    if do_backup:
        if backup_configs(note="auto_snapshot_before_deploy", interactive=False) is None:
            return False

    known_plugins = set(catalog.plugin_ids())
    plugins_to_enable = [uid for uid in chosen_configs if uid in known_plugins]
    for uid in chosen_configs:
        if uid not in known_plugins:
            log_msg("WARN", f"unknown plugin skipped: {uid}")
    # Optional blueprint assists: only when their plugin is actually present
    # in this install (manifest-only supplies may have retired the directory).
    if do_wallpapers and "wallpapers" in known_plugins and "wallpapers" not in plugins_to_enable:
        plugins_to_enable.append("wallpapers")
    if "theme" in known_plugins and "theme" not in plugins_to_enable:
        plugins_to_enable.append("theme")

    failed_items: List[str] = []
    wallpaper_ok: Optional[bool] = None
    for uid in plugins_to_enable:
        steps_res = (engine.plugin_on(uid, config_only=True) if mode == "config" else
                     engine.plugin_on(uid, install_packages=plugin_package_installer))
        if not steps_res or not all(s.ok for s in steps_res):
            failed_items.append(uid)
        for line in format_steps(steps_res):
            print(f"  {line}")
        if uid == "wallpapers":
            wallpaper_ok = bool(steps_res) and all(s.ok for s in steps_res)

    # The compositor templates launch the shell through the gateway scripts,
    # and no plugin transaction above deploys them. Synced before the failure
    # check: the plugins that did enable still point at them.
    _sync_gateway_scripts()

    if failed_items:
        render_completion_screen(
            mode=mode,
            chosen_items=chosen_configs,
            preserved_lines=[],
            wallpaper_ok=wallpaper_ok,
            failed_items=failed_items,
        )
        return False

    complete = render_completion_screen if mode == "config" else _finish_successful_deploy
    complete(
        mode=mode,
        chosen_items=chosen_configs,
        preserved_lines=[],
        wallpaper_ok=wallpaper_ok,
    )
    return True


def offer_overwrite_upgrade(flag: str = "") -> bool:
    """Redeploy recorded enabled plugins without implicitly enabling dependencies."""
    if flag == "--no-deploy":
        return True
    records = store.all_plugins()
    enabled = {uid for uid, rec in records.items() if rec["state"] == "enabled"}
    graph = catalog.dependency_graph()
    items = catalog.resolve_order({uid: deps for uid, deps in graph.items() if uid in enabled})

    notices = []
    for uid in discover_config_items():
        try:
            ghost = uid not in records and catalog.load_plugin(uid).is_atomic and config_item_dest(uid).exists()
        except (OSError, ValueError):
            ghost = False
        if ghost:
            notices.append(msg("update_ghost_hint", uid))

    def refresh(selected: List[str], backup: bool) -> bool:
        preserved = []
        groups = {}
        if not selected:
            print(msg("log_no_components_selected"))
            render_completion_screen("update", chosen_items=[], notice_lines=notices)
            return True
        if backup and backup_configs(note="before-update", interactive=False) is None:
            return False
        for uid in selected:
            steps = engine.plugin_on(uid, refresh=True, force=flag == "--force")
            for line in format_steps(steps):
                print(f"  {line}")
            for step in steps:
                preserved.extend(step.preserved)
                for rel, kind in step.carried.items():
                    target = config_item_dest(uid)
                    leaf = target if target.is_file() else target / rel
                    display = f"~/{leaf.relative_to(get_env().home)}" if leaf.is_relative_to(get_env().home) else str(leaf)
                    groups.setdefault(kind, []).append(display)
            if not steps or any(not step.ok for step in steps):
                render_completion_screen("update", chosen_items=selected, failed_items=[uid])
                return False
        _sync_gateway_scripts()
        _finish_successful_deploy("update", chosen_items=selected, preserved_lines=preserved,
                                  carried_groups=groups, notice_lines=notices)
        return True

    if flag in ("--force", "--deploy") or not sys.stdin.isatty():
        return refresh(items, backup=True)

    # Interactive choice menu
    options = [
        MenuItem(label=msg("overwrite_opt1")),
        MenuItem(label=msg("overwrite_opt2")),
        MenuItem(label=msg("overwrite_opt3"), style="subtle"),
    ]
    menu = Menu("overwrite_title", options, hint_key="submenu_hint")
    choice = menu.run()

    if choice == 0:
        chosen = run_master_component_menu(is_update=True, mode="full")
        if chosen:
            print(msg("upgrading_selected"))
            selected = set(chosen["configs"])
            if chosen["wallpapers"]:
                selected.add("wallpapers")
            return refresh([item for item in items if item in selected], chosen["backup"])
    elif choice == 1:
        print(msg("diff_viewer_title"))
        config_items = items
        diff_cmds = []
        for it in config_items:
            src = config_item_src(it)
            dest = config_item_dest(it)
            if src.exists() and dest.exists():
                diff_cmds.append(["diff", "-urN", "--color=always", str(dest), str(src)])
        if diff_cmds:
            with ask.suspend():
                if shutil.which("less"):
                    pager = subprocess.Popen(["less", "-R"], stdin=subprocess.PIPE, text=True)
                    for cmd in diff_cmds:
                        if pager.poll() is not None:
                            break
                        subprocess.run(cmd, stdout=pager.stdin, stderr=subprocess.STDOUT, check=False)
                    if pager.stdin:
                        try:
                            pager.stdin.close()
                        except (BrokenPipeError, OSError):
                            pass
                    pager.wait()
                else:
                    for cmd in diff_cmds:
                        subprocess.run(cmd, check=False)
    else:
        print(msg("log_config_deploy_skipped"))
    return True


def check_new_deps_post_update() -> None:
    """Check for newly introduced core dependencies after a repository update."""
    missing = get_missing_deps()
    if not missing:
        return
    print(msg("new_deps_detected", " ".join(missing)))
    if not sys.stdin.isatty():
        log_msg("INFO", f"Auto-installing new deps non-interactively: {' '.join(missing)}")
        install_selected_deps(missing)
        return
    if prompt_confirm("prompt_install_missing_deps", "y", context=[msg("new_deps_detected", " ".join(missing))]):
        install_selected_deps(missing)
    elif ask.owns_tty():
        print(msg("deps_install_skipped"))
