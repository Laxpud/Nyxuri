"""Install and update orchestration with pre-flight checks."""

import os
import shutil
import subprocess
import sys
from typing import Dict, List, Optional

from laxland.system.compositors import COMPOSITORS, detect_preferred_wm
from laxland.system.env import get_env, log_msg
from laxland.system.steps import describe_steps
from laxland.deploy import (
    config_item_dest,
    config_item_src,
    deploy_selected_configs,
    discover_config_items,
    discover_manifest_apps,
    discover_optional_apps,
    render_completion_screen,
    run_user_hooks,
)
from laxland.deploy.deploy import (
    enable_theme_plugin as _enable_theme,
    enable_wallpapers_plugin as _enable_wallpapers,
    sync_gateway_scripts as _sync_gateway_scripts,
    wallpapers_pack_present,
)
from laxland.system.platform import (
    PackageRequirements,
    core_requirements,
    current_platform,
    missing_fedora_repos,
    resolve_requirements,
    unsupported_platform_reason,
)
from laxland.system.pkg import (
    DependencyProbe,
    ensure_fedora_repos,
    is_dep_installed,
    get_missing_deps,
    install_selected_deps,
    plugin_package_installer,
)
from laxland.deploy import catalog, engine
from laxland.state import store
from laxland.state.backup import backup_configs
from laxland.system.i18n import msg
from laxland.system import ask
from laxland.system.ask import CheckboxEntry, CheckboxList, Menu, MenuItem, prompt_confirm
from laxland.system.steps import format_steps
from laxland.deploy.atomic import CarryPolicy

_ORIG_IS_DEP_INSTALLED = is_dep_installed


def install_candidates(manifests, *, files_only: bool) -> List[str]:
    """Both atomic and shared payloads are selectable; assets have a separate control."""
    return [name for name, m in manifests.items() if name not in ("theme", "wallpapers")
            and not m.is_runtime and not (files_only and m.is_hook_only)]


def build_master_component_entries(is_update: bool = False, mode: str = "full") -> List[CheckboxEntry]:
    """Build CheckboxEntry items for choosing configs, wallpapers, and backup behavior."""
    manifests = dict(discover_manifest_apps())
    items = install_candidates(manifests, files_only=is_update or mode == "config")
    enabled = set()
    if is_update:
        enabled = {uid for uid, rec in store.all_plugins().items() if rec.get("state") == "enabled"}
        items = [name for name in items if name in enabled]
    entries: List[CheckboxEntry] = []
    custom_probe = (
        is_dep_installed
        if (mode == "full" and not is_update and is_dep_installed is not _ORIG_IS_DEP_INSTALLED)
        else None
    )
    probe = DependencyProbe() if (mode == "full" and not is_update and custom_probe is None) else None
    requirements = {name: resolve_requirements(m, probe.platform) for name, m in manifests.items()} if probe else {}
    if not is_update and probe is not None:
        for name in items:
            if name in requirements and not requirements[name].supported:
                entries.append(CheckboxEntry(key="skip_" + name, label=requirements[name].description()[0], is_separator=True))
        items = [name for name in items if name not in requirements or requirements[name].supported]

    wm_items = [i for i in items if i in COMPOSITORS]
    app_items = [i for i in items if i not in COMPOSITORS]
    preferred_wm = detect_preferred_wm()

    # 1. Window Managers (Radio - Single Selection)
    if wm_items:
        entries.append(CheckboxEntry(key="sep_wm", label=msg("master_item_wm_section"), is_separator=True))
        desktop_env = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
        for wm in wm_items:
            m = manifests.get(wm)
            label = msg("master_item_config", wm)
            if m is not None and m.support == "community":
                label = f"{label} ({msg('support_community')})"
            elif m is not None and m.support == "experimental":
                label = f"{label} ({msg('support_experimental')})"
            is_running = (wm in desktop_env or desktop_env in wm) if desktop_env else False
            if custom_probe is not None:
                is_inst = custom_probe(wm)
            else:
                is_inst = probe is not None and not probe.missing(requirements[wm])
            if is_running:
                label = f"{label}  {msg('running')}"
            elif is_inst:
                label = f"{label}  {msg('installed')}"
            elif probe is not None or custom_probe is not None:
                label = f"{label}  {msg('missing')}"

            is_checked = (wm == preferred_wm)
            entries.append(CheckboxEntry(
                key=f"config_{wm}",
                label=label,
                checked=is_checked,
                radio_group="wm",
                note=m.summary() if m is not None else "",
            ))

    # 2. Desktop Apps & Components
    if app_items:
        entries.append(CheckboxEntry(key="sep_apps", label=msg("master_item_apps_section"), is_separator=True))
        optional_set = set(discover_optional_apps())
        for item in app_items:
            m = manifests.get(item)
            label = msg("master_item_config", item)
            if m is not None and m.support == "community":
                label = f"{label} ({msg('support_community')})"
            elif m is not None and m.support == "experimental":
                label = f"{label} ({msg('support_experimental')})"
            checked = True
            if item in optional_set and not is_update:
                if m is not None:
                    if custom_probe is not None:
                        probe_name = m.packages_repo[0] if m.packages_repo else (
                            m.packages_aur[0] if m.packages_aur else item)
                        is_inst = custom_probe(probe_name)
                        label = f"{label}  {msg('installed') if is_inst else msg('missing')}"
                        if not is_inst:
                            checked = False
                    elif probe is None:
                        checked = False
                    else:
                        is_inst = not probe.missing(requirements[item])
                        label = f"{label}  {msg('installed') if is_inst else msg('missing')}"
                        if not is_inst:
                            checked = False
            entries.append(CheckboxEntry(
                key=f"config_{item}",
                label=label,
                checked=checked,
                note=m.summary() if m is not None else "",
            ))

    if (not is_update and mode == "full") or (is_update and "wallpapers" in enabled):
        # 2. Heavy assets (wallpapers)
        wp_checked = not wallpapers_pack_present()
        wp_status = msg("status_wallpapers_installed") if wallpapers_pack_present() else msg("status_wallpapers_missing")
        wp_m = manifests.get("wallpapers")
        entries.append(CheckboxEntry(
            key="assets_wallpapers",
            label=msg("master_item_asset", wp_status),
            checked=wp_checked,
            note=wp_m.summary() if wp_m is not None else "",
        ))

    # 3. Behavior: Backup
    entries.append(CheckboxEntry(key="sep_behavior", label=msg("master_item_behavior"), is_separator=True))
    entries.append(CheckboxEntry(
        key="behavior_backup",
        label=msg("master_item_backup"),
        checked=True,
        note=msg("master_note_backup"),
    ))
    return entries


def parse_master_selection(chosen_keys: List[str]) -> dict:
    """Convert selected checklist keys into the selection dictionary."""
    return {
        "configs": [k.removeprefix("config_") for k in chosen_keys if k.startswith("config_")],
        "wallpapers": "assets_wallpapers" in chosen_keys,
        "backup": "behavior_backup" in chosen_keys,
    }


def run_master_component_menu(is_update: bool = False, mode: str = "full") -> Optional[dict]:
    """Interactive checklist for choosing configs, wallpapers, and backup behavior."""
    entries = build_master_component_entries(is_update=is_update, mode=mode)
    chk = CheckboxList("master_menu_title", entries, hint_key="selective_hint")
    chosen_keys = chk.run()
    if chosen_keys is None:
        return None
    return parse_master_selection(chosen_keys)


def _configs_need_root(chosen_configs: List[str]) -> bool:
    known = set(catalog.plugin_ids())
    for uid in chosen_configs:
        if uid not in known:
            continue
        try:
            m = catalog.load_plugin(uid)
        except Exception:
            continue
        if m.requires_root or m.system_paths:
            return True
    return False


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


def _update_carry_policy(items: List[str]) -> "CarryPolicy":
    """Update-grade ownership carry (#139): state baselines, 宁可错保.

    ``unknown=True``: a plugin without an enabled record (Ghost) has every
    dest entry carried — the update must never guess wrong about files it
    cannot attribute. Adoption paths (install/``on``) use ``unknown=False``.
    """
    return CarryPolicy(baselines=engine.carry_baselines(items), unknown=True)


def _resnapshot_after_deploy(items: List[str], policy: Optional[CarryPolicy]) -> None:
    """Re-baseline enabled plugins after an out-of-band deploy + hook replay."""
    if policy is None:
        engine.resnapshot_plugins(items, carried={})
    else:
        engine.resnapshot_plugins(items, carried=policy.carried)


def _ghost_notices(items: List[str], policy: Optional[CarryPolicy]) -> List[str]:
    """Per-plugin notices for deployed-but-unregistered (Ghost) plugins (#139)."""
    baselines = policy.baselines if policy is not None else engine.carry_baselines(items)
    notices = []
    for item in items:
        if baselines.get(item) is not None:
            continue
        try:
            dest = config_item_dest(item)
        except Exception:
            continue
        if dest.exists() or dest.is_symlink():
            notices.append(msg("update_ghost_hint", item))
    return notices


def _carried_groups(items: List[str], policy: Optional[CarryPolicy]) -> Dict[str, List[str]]:
    """Carried display paths grouped by kind, for the completion screen.

    Report credibility (#139 field report): "your changes", "your files" and
    "unknown origin" are different verdicts — they must not share one bucket.
    """
    if policy is None:
        return {}
    config_dir = get_env().config_dir
    groups: Dict[str, List[str]] = {}
    for item in items:
        for rel, kind in policy.carried.get(item, {}).items():
            dest = config_item_dest(item)
            disp = rel if dest == config_dir / rel else f"{item}/{rel}"
            groups.setdefault(kind, []).append(f"~/.config/{disp}")
    return groups


def _emit_summary(
    reporter,
    *,
    mode: str,
    chosen_items: Optional[List[str]] = None,
    preserved_lines: Optional[List[str]] = None,
    wallpaper_ok: Optional[bool] = None,
    failed_items: Optional[List[str]] = None,
    hook_diagnostics: Optional[List[str]] = None,
    notice_lines: Optional[List[str]] = None,
    carried_groups: Optional[Dict[str, List[str]]] = None,
) -> None:
    """Emit structured summary data to a TUI TaskScreen reporter."""
    if chosen_items is None:
        chosen_items = discover_config_items()
    failed = list(failed_items or [])
    ok = not failed
    headline = (
        msg("tui_summary_failed")
        if failed
        else (msg("tui_summary_update_ok") if mode == "update" else msg("tui_summary_ok"))
    )

    rows = []
    if failed:
        rows.append((msg("tui_kv_configs"), msg("summary_item_configs_failed", ", ".join(failed)).split(":", 1)[-1].strip(), "fail"))
    elif chosen_items:
        rows.append((msg("tui_kv_configs"), msg("summary_item_configs_ok", len(chosen_items)).split(":", 1)[-1].strip(), "ok"))
    else:
        rows.append((msg("tui_kv_configs"), msg("summary_item_configs_skip").split(":", 1)[-1].strip(), "warn"))

    if mode in ("full", "update"):
        if wallpaper_ok:
            wp_val, wp_kind = msg("summary_item_wallpapers_existing").split(":", 1)[-1].strip(), "ok"
        elif wallpaper_ok is False:
            wp_val, wp_kind = msg("summary_item_wallpapers_failed").split(":", 1)[-1].strip(), "fail"
        elif wallpapers_pack_present():
            wp_val, wp_kind = msg("summary_item_wallpapers_existing").split(":", 1)[-1].strip(), "ok"
        else:
            wp_val, wp_kind = msg("summary_item_wallpapers_skip").split(":", 1)[-1].strip(), "warn"
        rows.append((msg("tui_kv_wallpapers"), wp_val, wp_kind))

    if mode == "full":
        missing_deps = get_missing_deps()
        if not missing_deps:
            rows.append((msg("tui_kv_deps"), msg("summary_item_deps_ok").split(":", 1)[-1].strip(), "ok"))
        else:
            rows.append((msg("tui_kv_deps"), msg("summary_item_deps_skip").split(":", 1)[-1].strip(), "warn"))

    sections = []
    if hook_diagnostics:
        sections.append((msg("summary_section_hooks"), list(hook_diagnostics)))
    if preserved_lines:
        sections.append((msg("summary_section_preserved"), sorted(set(preserved_lines))))
    if carried_groups:
        for kind, key in (
            ("modified", "summary_section_modified"),
            ("user", "summary_section_user_files"),
            ("unknown", "summary_section_unknown"),
        ):
            lines = carried_groups.get(kind) or []
            if lines:
                sections.append((msg(key), sorted(set(lines))))
    if notice_lines:
        sections.append((msg("summary_section_notice"), list(notice_lines)))
    if ok:
        comps = [c for c in (chosen_items or []) if c in COMPOSITORS]
        wm = comps[0] if comps else detect_preferred_wm()
        start_cmd = "niri-session" if wm == "niri" else wm
        rows.append((msg("tui_kv_next"), msg("tui_summary_next_hint", start_cmd), None))

    reporter.summary(ok, headline, rows, sections)


def _plugin_tag(uid: str) -> str:
    try:
        m = catalog.load_plugin(uid)
        if m.is_runtime:
            return "runtime"
        if m.is_hook_only:
            return "hook-only"
        if m.merge:
            return "merge"
    except Exception:
        pass
    from laxland.state import store

    rec = store.get_plugin(uid) or {}
    return str(rec.get("form") or "default")


def _enable_plugin_with_reporter(
    reporter,
    uid: str,
    *,
    pkg_installer=plugin_package_installer,
    config_only: bool = False,
) -> List[engine.Step]:
    key = f"plugin:{uid}"
    reporter.step_start(key, uid, tag=_plugin_tag(uid))
    steps_res = (
        engine.plugin_on(uid, config_only=True)
        if config_only
        else engine.plugin_on(uid, install_packages=pkg_installer)
    )
    described = describe_steps(steps_res)
    all_ok = bool(steps_res) and all(s.ok for s in steps_res)
    if not described:
        reporter.step_finish(key, "ok" if all_ok else "fail")
        return steps_res
    kinds = [k for k, _ in described]
    if not all_ok or "fail" in kinds:
        status = "fail"
    elif all(k == "skip" for k in kinds):
        status = "skip"
    else:
        status = "ok"
    primary = described[0][1]
    if status == "skip":
        reporter.step_finish(key, "skip", tag=primary.removeprefix(f"{uid}: ").strip())
    else:
        for kind, line in described[1:]:
            reporter.step_line(key, line, kind=kind)
        reporter.step_finish(key, status, primary if status == "fail" else "")
    return steps_res


def _collect_fedora_missing_repos(
    missing_core: List[str],
    chosen_configs: List[str],
    do_wallpapers: bool,
) -> tuple[List[str], Dict[str, PackageRequirements], tuple[str, ...]]:
    """Collect Fedora core/plugin package requirements that may need third-party repos."""
    core_reqs = core_requirements("fedora")
    core_repo_missing = [p for p in missing_core if p in core_reqs.packages_repo]

    known = set(catalog.plugin_ids())
    check_uids = [u for u in chosen_configs if u in known]
    if do_wallpapers and "wallpapers" in known and "wallpapers" not in check_uids:
        check_uids.append("wallpapers")
    if "theme" in known and "theme" not in check_uids:
        check_uids.append("theme")

    plugin_reqs: Dict[str, PackageRequirements] = {}
    for uid in check_uids:
        try:
            m = catalog.load_plugin(uid)
            reqs = resolve_requirements(m, "fedora")
            if not reqs.supported:
                continue
            miss = engine.missing_packages(m)
            miss_repo = [p for p in miss if p in reqs.packages_repo]
            if miss_repo:
                plugin_reqs[uid] = PackageRequirements(packages_repo=miss_repo, repos=reqs.repos)
        except Exception:
            continue

    return core_repo_missing, plugin_reqs, (core_reqs.repos if core_repo_missing else ())


def install_configs_workflow(
    mode: str = "full",
    *,
    selection: Optional[dict] = None,
    reporter=None,
    skip_packages: bool = False,
    auto_aur: Optional[bool] = None,
    auto_fedora_repos: Optional[bool] = None,
    upgrade_mpvpaper: Optional[bool] = None,
) -> bool:
    """Full execution pipeline for dotfiles, dependencies, wallpapers, and hooks."""
    store.read_state()
    if mode == "full" and current_platform() == "unsupported":
        print(msg("distro_unsupported", unsupported_platform_reason()), file=sys.stderr)
        return False
    if mode == "full" and current_platform() == "arch" and not shutil.which("pacman"):
        print(msg("distro_unsupported", unsupported_platform_reason()), file=sys.stderr)
        return False
    if selection is not None:
        chosen_configs = list(selection.get("configs") or [])
        do_wallpapers = bool(selection.get("wallpapers"))
        do_backup = bool(selection.get("backup"))
    elif sys.stdin.isatty():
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

    if selection is None:
        _phase_preflight_check(mode, chosen_configs, do_wallpapers, do_backup)

    # Step counting
    steps = 1
    if mode == "full":
        steps += 1  # deps
    steps += 1  # component deployment
    cur_step = 0

    # 1. Deps (and upfront Fedora third-party repo authorization)
    fedora_repo_consent = auto_fedora_repos
    fedora_enabled_repos: frozenset[str] = frozenset()
    if mode == "full" and not skip_packages:
        cur_step += 1
        missing = get_missing_deps()
        if current_platform() == "fedora":
            core_repo_missing, plugin_reqs, declared_core_repos = _collect_fedora_missing_repos(
                missing, chosen_configs, do_wallpapers
            )
            pending_repos = missing_fedora_repos(
                core_repo_missing,
                plugins=plugin_reqs,
                declared_repos=declared_core_repos,
            )
            if pending_repos:
                if reporter is not None:
                    reporter.phase(msg("tui_phase_deps"))
                    reporter.step_start("fedora-repos", msg("tui_step_fedora_repos"))
                ok_repos = ensure_fedora_repos(
                    core_repo_missing,
                    plugins=plugin_reqs,
                    declared_repos=declared_core_repos,
                    auto_confirm=auto_fedora_repos,
                )
                if ok_repos:
                    fedora_enabled_repos = frozenset(r.id for r in pending_repos)
                    if reporter is not None:
                        reporter.step_finish("fedora-repos", "ok", msg("tui_step_fedora_repos_ok"))
                else:
                    # Do not re-prompt per plugin; affected plugins will fail visibly.
                    fedora_repo_consent = False
                    if reporter is not None:
                        fail_label = (
                            msg("tui_step_fedora_repos_declined")
                            if auto_fedora_repos is False
                            else msg("tui_step_fedora_repos_failed")
                        )
                        reporter.step_finish("fedora-repos", "fail", fail_label)

        if reporter is not None:
            reporter.phase(msg("tui_phase_deps"))
            reporter.step_start("deps", msg("tui_step_checking_deps"))
            if not missing:
                reporter.step_finish("deps", "ok", msg("tui_step_deps_ready"))
            else:
                ok_deps = install_selected_deps(
                    missing,
                    auto_aur=auto_aur,
                    auto_fedora_repos=fedora_repo_consent,
                    already_enabled_repos=fedora_enabled_repos,
                    upgrade_mpvpaper=upgrade_mpvpaper,
                )
                reporter.step_finish(
                    "deps",
                    "ok" if ok_deps else "fail",
                    msg("tui_step_deps_installed", len(missing)) if ok_deps else msg("tui_step_deps_failed"),
                )
                if not ok_deps:
                    return False
        else:
            print(msg("install_step_deps", f"{cur_step}/{steps}"))
            if missing and not install_selected_deps(
                missing,
                auto_fedora_repos=fedora_repo_consent,
                already_enabled_repos=fedora_enabled_repos,
            ):
                return False

    # 2. Deploy plugins (single activation pipeline)
    cur_step += 1
    if do_backup:
        if reporter is not None:
            reporter.phase(msg("tui_phase_snapshot"))
            reporter.step_start("snapshot", msg("tui_step_snapshot_creating"))
            snap = backup_configs(note="auto_snapshot_before_deploy", interactive=False)
            reporter.step_finish(
                "snapshot",
                "ok" if snap else "fail",
                f"{msg('tui_step_snapshot_saved')}: {snap.name}" if snap else msg("tui_step_snapshot_skipped"),
            )
            if snap is None:
                return False
        else:
            print(msg("install_step_configs", f"{cur_step}/{steps}"))
            if backup_configs(note="auto_snapshot_before_deploy", interactive=False) is None:
                return False
    elif reporter is None:
        print(msg("install_step_configs", f"{cur_step}/{steps}"))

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

    if reporter is not None:
        reporter.phase(msg("tui_phase_plugins", len(plugins_to_enable)))

    failed_items: List[str] = []
    wallpaper_ok: Optional[bool] = None
    config_only = mode == "config" or skip_packages
    if config_only:
        pkg_installer = None
    elif auto_aur is not None or fedora_repo_consent is not None or fedora_enabled_repos:
        pkg_installer = lambda uid_arg, miss: plugin_package_installer(
            uid_arg,
            miss,
            auto_aur=auto_aur,
            auto_fedora_repos=fedora_repo_consent,
            already_enabled_repos=fedora_enabled_repos,
        )
    else:
        pkg_installer = plugin_package_installer

    for uid in plugins_to_enable:
        if reporter is not None:
            steps_res = _enable_plugin_with_reporter(
                reporter, uid, pkg_installer=pkg_installer, config_only=config_only
            )
        else:
            steps_res = (
                engine.plugin_on(uid, config_only=True)
                if config_only
                else engine.plugin_on(uid, install_packages=pkg_installer)
            )
            for line in format_steps(steps_res):
                print(f"  {line}")
        if not steps_res or not all(s.ok for s in steps_res):
            failed_items.append(uid)
        if uid == "wallpapers":
            wallpaper_ok = bool(steps_res) and all(s.ok for s in steps_res)

    if not failed_items and plugins_to_enable:
        store.mark_onboarded()

    # The compositor templates launch the shell through the gateway scripts,
    # and no plugin transaction above deploys them. Synced before the failure
    # check: the plugins that did enable still point at them.
    _sync_gateway_scripts()

    if reporter is not None:
        hook_diags: List[str] = []
        if not failed_items and mode != "config":
            hooks_dir = get_env().nyx_dir / "hooks"
            has_user_hooks = hooks_dir.is_dir() and any(p.is_file() for p in hooks_dir.glob("*.sh"))
            if has_user_hooks:
                reporter.phase(msg("tui_phase_hooks"))
                reporter.step_start("user-hooks", msg("tui_phase_hooks"))
                hook_diags = run_user_hooks()
                reporter.step_finish(
                    "user-hooks",
                    "warn" if hook_diags else "ok",
                    msg("tui_step_user_hooks_warn") if hook_diags else msg("tui_step_user_hooks_ok"),
                )
        _emit_summary(
            reporter,
            mode=mode,
            chosen_items=chosen_configs,
            preserved_lines=[],
            wallpaper_ok=wallpaper_ok,
            failed_items=failed_items,
            hook_diagnostics=hook_diags,
        )
        return not failed_items

    if failed_items:
        render_completion_screen(
            mode=mode,
            chosen_items=chosen_configs,
            preserved_lines=[],
            wallpaper_ok=wallpaper_ok,
            failed_items=failed_items,
        )
        return False

    # Completion
    complete = render_completion_screen if mode == "config" else _finish_successful_deploy
    complete(
        mode=mode,
        chosen_items=chosen_configs,
        preserved_lines=[],
        wallpaper_ok=wallpaper_ok,
    )
    return True


def offer_overwrite_upgrade(
    flag: str = "",
    *,
    selection: Optional[dict] = None,
    reporter=None,
) -> bool:
    """Redeploy recorded enabled plugins without implicitly enabling dependencies."""
    if flag == "--no-deploy":
        return True
    records = store.all_plugins()
    enabled = {uid for uid, rec in records.items() if rec.get("state") == "enabled"}
    graph = catalog.dependency_graph()
    items = catalog.resolve_order({uid: deps for uid, deps in graph.items() if uid in enabled})

    notices: List[str] = []
    for uid in discover_config_items():
        try:
            ghost = uid not in records and catalog.load_plugin(uid).is_atomic and config_item_dest(uid).exists()
        except (OSError, ValueError):
            ghost = False
        if ghost:
            notices.append(msg("update_ghost_hint", uid))

    def refresh(selected: List[str], backup: bool) -> bool:
        preserved: List[str] = []
        groups: Dict[str, List[str]] = {}
        if not selected:
            if reporter is not None:
                _emit_summary(reporter, mode="update", chosen_items=[], notice_lines=notices)
            else:
                print(msg("log_no_components_selected"))
                render_completion_screen("update", chosen_items=[], notice_lines=notices)
            return True
        if backup and backup_configs(note="before-update", interactive=False) is None:
            if reporter is not None:
                _emit_summary(reporter, mode="update", chosen_items=selected, failed_items=["snapshot"], notice_lines=notices)
            return False
        if reporter is not None:
            reporter.phase(msg("tui_phase_upgrade", len(selected)))
            reporter.step_start("upgrade-deploy", msg("tui_phase_upgrade", len(selected)))
        for uid in selected:
            steps = engine.plugin_on(uid, refresh=True, force=flag == "--force")
            for line in format_steps(steps):
                if reporter is not None:
                    reporter.step_line("upgrade-deploy", line, kind="fail" if any(not s.ok for s in steps) else "ok")
                else:
                    print(f"  {line}")
            for step in steps:
                preserved.extend(step.preserved)
                for rel, kind in step.carried.items():
                    target = config_item_dest(uid)
                    leaf = target if target.is_file() else target / rel
                    display = f"~/{leaf.relative_to(get_env().home)}" if leaf.is_relative_to(get_env().home) else str(leaf)
                    groups.setdefault(kind, []).append(display)
            if not steps or any(not step.ok for step in steps):
                if reporter is not None:
                    reporter.step_finish("upgrade-deploy", "fail")
                    _emit_summary(reporter, mode="update", chosen_items=selected, failed_items=[uid], notice_lines=notices)
                else:
                    render_completion_screen("update", chosen_items=selected, failed_items=[uid])
                return False
        if reporter is not None:
            reporter.step_finish("upgrade-deploy", "ok")
        _sync_gateway_scripts()
        if reporter is not None:
            hook_diags = run_user_hooks()
            _emit_summary(
                reporter,
                mode="update",
                chosen_items=selected,
                preserved_lines=preserved,
                carried_groups=groups,
                notice_lines=notices,
                hook_diagnostics=hook_diags,
            )
        else:
            _finish_successful_deploy(
                "update",
                chosen_items=selected,
                preserved_lines=preserved,
                carried_groups=groups,
                notice_lines=notices,
            )
        return True

    if flag in ("--force", "--deploy"):
        return refresh(items, backup=True)

    if selection is not None:
        chosen = selection
    elif not sys.stdin.isatty():
        return refresh(items, backup=True)
    else:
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
        elif choice == 1:
            print(msg("diff_viewer_title"))
            diff_cmds = []
            for it in items:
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
            return True
        else:
            print(msg("log_config_deploy_skipped"))
            return True

    if not chosen:
        return True
    selected_set = set(chosen.get("configs") or [])
    if chosen.get("wallpapers"):
        selected_set.add("wallpapers")
    if not selected_set:
        if reporter is None:
            print(msg("log_no_components_selected"))
        return True
    return refresh([item for item in items if item in selected_set], bool(chosen.get("backup", True)))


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
