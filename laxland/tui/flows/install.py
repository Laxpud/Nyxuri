"""Install preflight, overview probe, and quick-action TUI flows."""

from contextlib import redirect_stderr, redirect_stdout
import io
from typing import List, Optional

from laxland.system.i18n import msg
from laxland.tui.app import TaskScreen, plain
from laxland.tui.flows.core import (
    Cancelled,
    Session,
    _TaskReporter,
    _needs_root,
    _run_outcome_task,
)
from laxland.tui.record import is_ok


def _build_preflight_context(
    selection: dict,
    *,
    is_update: bool,
    mode: str,
) -> dict:
    """Compute all package/AUR/mpvpaper/sudo requirements upfront before TaskScreen."""
    from laxland.deploy import catalog, engine
    from laxland.system.compositors import COMPOSITORS, detect_preferred_wm
    from laxland.system.pkg import (
        aur_helper_usable,
        get_missing_deps,
        probe_mpvpaper_leak,
    )
    from laxland.deploy.workflows import _configs_need_root

    chosen_configs = list(selection.get("configs") or [])
    do_wallpapers = bool(selection.get("wallpapers"))

    selected_wms = [c for c in chosen_configs if c in COMPOSITORS]
    if len(selected_wms) > 1:
        preferred = detect_preferred_wm()
        chosen_wm = preferred if preferred in selected_wms else selected_wms[0]
        chosen_configs = [c for c in chosen_configs if c not in COMPOSITORS or c == chosen_wm]
        selection["configs"] = chosen_configs

    skip_packages = mode == "config"
    missing_core: List[str] = []
    plugin_missing: List[str] = []
    needs_aur = False
    mpv_leak_ver: Optional[str] = None

    from laxland.system.platform import (
        PackageRequirements,
        core_requirements,
        current_platform,
        missing_fedora_repos,
        resolve_requirements,
    )

    platform = current_platform()
    fedora_plugin_reqs: dict[str, PackageRequirements] = {}
    if not skip_packages:
        if mode == "full" and not is_update:
            missing_core = get_missing_deps()
            if platform == "arch":
                if "mpvpaper" in missing_core:
                    needs_aur = True
                mpv_leak_ver = probe_mpvpaper_leak()
        known = set(catalog.plugin_ids())
        check_uids = [u for u in chosen_configs if u in known]
        if "theme" in known and "theme" not in check_uids:
            check_uids.append("theme")
        if do_wallpapers and "wallpapers" in known and "wallpapers" not in check_uids:
            check_uids.append("wallpapers")
        for uid in check_uids:
            try:
                m = catalog.load_plugin(uid)
                miss = engine.missing_packages(m)
                if miss:
                    plugin_missing.extend(miss)
                    reqs = resolve_requirements(m, platform)
                    if platform == "arch" and any(p in reqs.packages_aur for p in miss):
                        needs_aur = True
                    elif platform == "fedora":
                        miss_repo = [p for p in miss if p in reqs.packages_repo]
                        if miss_repo:
                            fedora_plugin_reqs[uid] = PackageRequirements(
                                packages_repo=miss_repo, repos=reqs.repos
                            )
            except Exception:
                continue

    fedora_missing_repos = []
    if platform == "fedora" and not skip_packages:
        core_reqs = core_requirements("fedora")
        missing_core_repo = [p for p in missing_core if p in core_reqs.packages_repo]
        fedora_missing_repos = missing_fedora_repos(
            missing_core_repo,
            plugins=fedora_plugin_reqs,
            declared_repos=core_reqs.repos if missing_core_repo else (),
        )

    need_aur_bootstrap = bool(platform == "arch" and needs_aur and not aur_helper_usable())
    needs_sudo = (
        (
            not skip_packages
            and (
                bool(missing_core)
                or bool(plugin_missing)
                or need_aur_bootstrap
                or bool(fedora_missing_repos)
                or (mode == "full" and not is_update)
            )
        )
        or _configs_need_root(chosen_configs)
    )
    return {
        "selection": selection,
        "skip_packages": skip_packages,
        "missing_core": missing_core,
        "plugin_missing": list(dict.fromkeys(plugin_missing)),
        "need_aur_bootstrap": need_aur_bootstrap,
        "fedora_missing_repos": fedora_missing_repos,
        "mpv_leak_ver": mpv_leak_ver,
        "needs_sudo": needs_sudo,
    }


def _confirm_preflight(s: Session, info: dict, *, is_update: bool, mode: str) -> Optional[dict]:
    from laxland.system.pkg import format_missing_fedora_repos

    selection = info["selection"]
    chosen_configs = selection["configs"]
    do_wallpapers = selection["wallpapers"]
    preview = ", ".join(chosen_configs[:4]) + ("…" if len(chosen_configs) > 4 else "")
    fedora_repos = info.get("fedora_missing_repos") or []

    ctx = [msg("tui_preflight_title")]
    if chosen_configs:
        ctx.append(msg("tui_preflight_configs", len(chosen_configs), preview))
    if do_wallpapers:
        ctx.append(msg("tui_preflight_wallpapers"))
    if info["skip_packages"]:
        ctx.append(msg("tui_preflight_skip_pkg"))
    elif mode == "full" and not is_update:
        ctx.append(msg("tui_preflight_deps"))
    if info["plugin_missing"]:
        pkgs_preview = ", ".join(info["plugin_missing"][:5]) + ("…" if len(info["plugin_missing"]) > 5 else "")
        ctx.append(msg("tui_on_packages", pkgs_preview))
    if info["need_aur_bootstrap"]:
        ctx.append(msg("tui_preflight_aur"))
    if fedora_repos:
        ctx.append(msg("tui_preflight_fedora_repos", ", ".join(r.name for r in fedora_repos)))
    if selection["backup"]:
        ctx.append(msg("tui_preflight_backup"))
    if info["needs_sudo"]:
        ctx.append(msg("tui_preflight_sudo"))

    if s.confirm(
        [msg("tui_preflight_body")],
        [msg("tui_preflight_start"), msg("tui_choice_cancel")],
        default=0,
        context=ctx,
    ) != 0:
        return None

    auto_fedora_repos: Optional[bool] = None
    if fedora_repos:
        repo_ctx = [plain(line).strip() for line in format_missing_fedora_repos(fedora_repos) if line.strip()]
        choice = s.confirm(
            [msg("tui_preflight_fedora_repos_body")],
            [msg("tui_preflight_fedora_repos_yes"), msg("tui_preflight_fedora_repos_no")],
            default=1,
            context=repo_ctx,
        )
        if choice is None:
            return None
        auto_fedora_repos = choice == 0

    upgrade_mpvpaper = False
    if info["mpv_leak_ver"]:
        choice = s.confirm(
            [msg("tui_preflight_mpvpaper", info["mpv_leak_ver"])],
            [msg("tui_preflight_mpvpaper_yes"), msg("tui_choice_no")],
            default=1,
        )
        if choice is None:
            return None
        upgrade_mpvpaper = choice == 0

    if info["needs_sudo"] and not s.backend.ensure_sudo():
        return None

    return {
        "selection": selection,
        "skip_packages": info["skip_packages"],
        "auto_aur": True if info["need_aur_bootstrap"] else None,
        "auto_fedora_repos": auto_fedora_repos,
        "upgrade_mpvpaper": upgrade_mpvpaper,
    }


def _preflight_selection(s: Session, *, is_update: bool, mode: str) -> Optional[dict]:
    """Run checklist + structured preflight confirmation + upfront sudo before TaskScreen."""
    from laxland.system.ask import CheckboxList
    from laxland.deploy.workflows import build_master_component_entries, parse_master_selection

    entries = s.loading(
        msg("tui_loading_components"),
        lambda: build_master_component_entries(is_update=is_update, mode=mode),
    )
    chk = CheckboxList("master_menu_title", entries, hint_key="selective_hint")
    chosen_keys = s.backend.checklist(chk, False)
    if s.backend.cancelled:
        s.backend.cancelled = False
        raise Cancelled
    if not chosen_keys:
        return None
    selection = parse_master_selection(chosen_keys)
    if not selection["configs"] and not selection["wallpapers"]:
        return None

    info = s.loading(
        msg("tui_loading_components"),
        lambda: _build_preflight_context(selection, is_update=is_update, mode=mode),
    )
    return _confirm_preflight(s, info, is_update=is_update, mode=mode)


def _run_install_with_plan(s: Session, mode: str, plan: dict) -> bool:
    from laxland.deploy.workflows import install_configs_workflow

    def _work(task: TaskScreen):
        kwargs = {
            "selection": plan["selection"],
            "reporter": _TaskReporter(task),
        }
        if plan.get("skip_packages"):
            kwargs["skip_packages"] = True
        if plan.get("auto_aur") is not None:
            kwargs["auto_aur"] = plan["auto_aur"]
        if plan.get("auto_fedora_repos") is not None:
            kwargs["auto_fedora_repos"] = plan["auto_fedora_repos"]
        if plan.get("upgrade_mpvpaper"):
            kwargs["upgrade_mpvpaper"] = True
        ok = s._run_in_task(
            task,
            install_configs_workflow,
            mode,
            **kwargs,
        )
        task.has_summary = True
        task.hold_open = True
        return ok

    res = s.run_task(msg("tui_install_title"), _work, hold_on_output=True)
    s.invalidate_workshop()
    return is_ok(res)


def _express_selection() -> dict:
    from laxland.system.compositors import get_main_wm
    from laxland.deploy.workflows import build_master_component_entries, parse_master_selection

    entries = build_master_component_entries(is_update=False, mode="full")
    main_wm = f"config_{get_main_wm()}"
    has_main_wm = any(e.key == main_wm for e in entries)
    chosen_keys: List[str] = []
    for e in entries:
        if e.is_separator:
            continue
        if e.radio_group == "wm" and has_main_wm:
            if e.key == main_wm:
                chosen_keys.append(e.key)
            continue
        if e.checked:
            chosen_keys.append(e.key)
    return parse_master_selection(chosen_keys)


def welcome_probe_line() -> str:
    """Ultra-concise 1-line local environment summary for WelcomeScreen."""
    import shutil
    from laxland.system.compositors import COMPOSITORS
    from laxland.system.env import get_env
    from laxland.system.pkg import aur_helper

    from laxland.system.platform import current_platform

    bits: List[str] = []
    platform = current_platform()
    if platform == "arch" and shutil.which("pacman"):
        bits.append("Arch")
        helper = aur_helper()
        if helper:
            bits.append(helper)
    elif platform in ("ubuntu", "fedora"):
        bits.append(platform.capitalize())
    else:
        bits.append(msg("tui_env_nonarch"))

    conf = get_env().config_dir
    probe_names = sorted(set(COMPOSITORS.keys()) | {"kitty", "fish", "noctalia"})
    existing = [name for name in probe_names if (conf / name).exists()]
    if existing:
        preview = ", ".join(existing[:3]) + ("…" if len(existing) > 3 else "")
        bits.append(msg("tui_env_existing", preview))
    return "   ".join(bits)


def probe_overview_state() -> dict:
    """Fast background probe for OverviewPane (theme, running shell, audit issues)."""
    from laxland.deploy import engine
    from laxland.state import store
    from laxland.system import shell as sh
    from laxland.system import theme as t

    try:
        theme_mode = t._mode_from_system()
    except Exception:
        theme_mode = ""
    shell_name = store.active_shell()
    try:
        running_name, running_pid = sh.probe_running_shell()
        shell_running = bool(running_name and running_pid)
    except Exception:
        shell_running = False
    try:
        audit = engine.audit_plugins()
        issues = sorted(
            (uid, st) for uid, st in audit.items() if st in ("Drifted", "Ghost")
        )
    except Exception:
        issues = []
    return {
        "theme": theme_mode,
        "shell": shell_name,
        "shell_running": shell_running,
        "issues": issues,
    }


def toggle_theme_inline() -> tuple[bool, str]:
    """Toggle dark/light theme quietly without opening TaskScreen."""
    from laxland.system import theme as t

    try:
        curr = t._mode_from_system()
        target = "light" if curr == "dark" else "dark"
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = t.sync(target)
        return rc == 0, target
    except Exception:
        return False, ""


def try_quick_plugin_on(s: Session, uid: str) -> tuple[bool, bool, str]:
    """Enable a single plugin inline when no package installs, cascade, or root needed.

    Returns (handled_inline, ok, toast_text).
    """
    from laxland.deploy import catalog, engine
    from laxland.state import store

    try:
        enabled = {u for u, r in store.all_plugins().items() if r.get("state") == "enabled"}
        incoming = [u for u in engine.plan_on(uid) if u not in enabled]
        if len(incoming) > 1 or _needs_root(incoming):
            return False, False, ""
        missing = [p for u in incoming for p in engine.missing_packages(catalog.load_plugin(u))]
        if missing:
            return False, False, ""
    except Exception:
        return False, False, ""

    try:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            steps = engine.plugin_on(uid)
        ok = bool(steps) and all(st.ok for st in steps)
        s.invalidate_workshop()
        if ok:
            return True, True, msg("tui_toast_on", uid)
        return True, False, msg("tui_failed")
    except Exception:
        return False, False, ""


def quick_form_apply(app: str, name: str) -> bool:
    """Apply a form quietly without opening TaskScreen."""
    from laxland.deploy import forms as f

    try:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            res = f.apply_form(app, name)
        return is_ok(res)
    except Exception:
        return False


def quick_slot_apply(app: str, slot: str, variant: str) -> bool:
    """Apply a slot variant quietly without opening TaskScreen."""
    from laxland.deploy import forms as f

    try:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            res = f.use_form(app, slot, variant)
        return is_ok(res)
    except Exception:
        return False


def welcome_action(s: Session, action: str):
    """Handle WelcomeScreen choice ('express' / 'custom' / 'skip')."""
    from laxland.state import store

    if action == "skip":
        store.mark_onboarded()
        return True

    if action == "express":
        from laxland.system.platform import current_platform

        mode = "full" if current_platform() in ("arch", "ubuntu", "fedora") else "config"
        plan = s.loading(
            msg("tui_loading_components"),
            lambda: _build_preflight_context(_express_selection(), is_update=False, mode=mode),
        )
        confirmed = _confirm_preflight(s, plan, is_update=False, mode=mode)
        if confirmed is None:
            return False
        ok = _run_install_with_plan(s, mode, confirmed)
    else:
        install(s)
        ok = store.is_onboarded()

    if not store.is_onboarded():
        return False

    after = s.choose(
        msg("tui_welcome_done_title"),
        [msg("tui_welcome_exit"), msg("tui_welcome_go_panel")],
        body=[msg("tui_welcome_done_body")],
    )
    if after == 0:
        return "exit"
    return True


def install(s: Session) -> None:
    import shutil
    from laxland.deploy.workflows import install_configs_workflow

    index = s.choose(
        msg("tui_install_title"),
        [msg("tui_install_full"), msg("tui_install_config")],
        body=[msg("tui_install_body")],
    )
    if index is None:
        return
    mode = ("full", "config")[index]
    if s.app is None:
        _run_outcome_task(s, msg("tui_install_title"), install_configs_workflow, mode)
        s.invalidate_workshop()
        return

    from laxland.system.platform import current_platform, unsupported_platform_reason

    platform = current_platform()
    if mode == "full" and (platform == "unsupported" or (platform == "arch" and not shutil.which("pacman"))):
        def _unsupported(task: TaskScreen):
            task.post_step_start("distro", msg("tui_install_title"))
            task.post_step_line("distro", unsupported_platform_reason())
            task.post_step_finish("distro", "fail", msg("distro_unsupported"))
            task.has_summary = True
            task.hold_open = True
            return False

        s.run_task(msg("tui_install_title"), _unsupported, hold_on_output=True)
        return

    plan = _preflight_selection(s, is_update=False, mode=mode)
    if plan is None:
        return
    _run_install_with_plan(s, mode, plan)

