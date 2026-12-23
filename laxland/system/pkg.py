"""Package management, dependency detection, and AUR integration."""

import json
import os
import re
import shutil
import subprocess
import sys
from functools import cached_property
from pathlib import Path
from typing import Dict, List, Optional

from laxland.system.env import AUR_DEPS, CORE_DEPS, timed_run
from laxland.system import platform as hosts
from laxland.system.i18n import msg
from laxland.system.ask import CheckboxEntry, CheckboxList, prompt_confirm, run_command
from laxland.system.width import pad_display

QUERY_TIMEOUT = 30
INSTALL_TIMEOUT = 1800
FLATHUB_REMOTE_URL = "https://dl.flathub.org/repo/flathub.remote"


def run(argv: list[str], *, capture: bool = False, timeout: int = INSTALL_TIMEOUT):
    """Keep external failures and timeouts visible as ordinary exit codes."""
    try:
        if capture:
            result = subprocess.run(argv, check=False, capture_output=True, text=True, timeout=timeout,
                                    env={**os.environ, "LC_ALL": "C"})
        else:
            result = run_command(argv, timeout)
        if result.returncode >= 0:
            return result
        return subprocess.CompletedProcess(
            result.args, 128 - result.returncode, result.stdout, result.stderr,
        )
    except subprocess.TimeoutExpired:
        result = subprocess.CompletedProcess(argv, 124, "", f"Timed out after {timeout}s: {argv[0]}")
    except OSError as error:
        result = subprocess.CompletedProcess(argv, 127, "", str(error))
    if not capture:
        print(result.stderr, file=sys.stderr)
    return result


def _is_cachyos() -> bool:
    return Path("/etc/cachyos-release").is_file()


def aur_helper() -> str | None:
    if hosts.current_platform() != "arch":
        return None
    candidates = ("shelly", "paru", "yay") if _is_cachyos() else ("paru", "yay", "shelly")
    for name in candidates:
        if shutil.which(name) and run([name, "--version"], capture=True, timeout=10).returncode == 0:
            return name
    return None


def preferred_manager() -> str:
    platform = hosts.current_platform()
    if platform == "arch":
        return aur_helper() or "pacman"
    if platform == "fedora":
        return hosts.dnf_command()
    return "apt" if platform == "ubuntu" else "unsupported"


_MANAGERS = {"arch": {"pacman", "shelly", "yay", "paru"}, "ubuntu": {"apt"}, "fedora": {"dnf", "dnf5"}}
_APT_NAME = r"[a-z0-9][a-z0-9+.-]*(?::[a-z0-9][a-z0-9-]*)?"
_SOURCE_ROW = re.compile(r"^\s*-?\d+\s+[A-Za-z][A-Za-z0-9+.-]*:")
_VERSION_ROW = re.compile(r"\s*(?:\*{3}\s+)?(\S+)\s+-?\d+(?:\s+\(phased \d+%\))?\s*")


def _validate_operands(packages, manager, action):
    pattern = r"[A-Za-z0-9][A-Za-z0-9@._+-]*"
    if manager == "apt":
        pattern = _APT_NAME + (r"(?:=[A-Za-z0-9.+:~-]+)?" if action == "install" else "")
    elif manager in ("dnf", "dnf5"):
        pattern = r"[A-Za-z0-9][A-Za-z0-9._+-]*"
    for name in packages:
        if not isinstance(name, str) or not re.fullmatch(pattern, name):
            raise ValueError(f"Invalid package operand: {name!r}")
        # APT interprets a trailing sign as an instruction to reverse the action.
        if manager == "apt" and name.endswith(("+", "-")):
            raise ValueError(f"Ambiguous APT operand: {name!r}")


def command(action: str, packages=(), *, source: str = "repo", automatic: bool = False,
            manager: str | None = None) -> list[str]:
    """Validate the operation before passing any operands to the host manager."""
    packages = [packages] if isinstance(packages, str) else list(packages)
    if action not in ("install", "remove", "upgrade") or source not in ("repo", "aur"):
        raise ValueError("Unsupported package operation")
    manager = manager or preferred_manager()
    if manager not in _MANAGERS.get(hosts.current_platform(), ()):
        raise ValueError("Unsupported package manager for this distribution")
    _validate_operands(packages, manager, action)
    if manager in ("apt", "dnf", "dnf5"):
        if source == "aur":
            raise ValueError("AUR packages require Arch")
        if action == "upgrade" and packages:
            raise ValueError("Upgrade does not accept package names")
        argv = ["sudo", "apt-get" if manager == "apt" else manager]
        if manager != "apt" and action == "remove":
            argv.append("--setopt=clean_requirements_on_remove=False")
        argv.append(action)
        if automatic:
            argv.append("-y")
        if action != "upgrade":
            argv.extend(["--", *packages])
        return argv
    if source == "aur" and manager == "pacman":
        raise ValueError("AUR requires paru, yay or shelly")
    if manager == "shelly":
        verb = {"install": "install", "remove": "remove", "upgrade": "upgrade"}[action]
        kind = "all" if action == "upgrade" else "aur" if source == "aur" else "standard"
        argv = [manager, verb, kind]
        if automatic:
            argv.append("--no-confirm")
    else:
        argv = ["sudo", "pacman"] if manager == "pacman" else [manager]
        argv.append({"install": "-S", "remove": "-Rns", "upgrade": "-Syu"}[action])
        if action == "install" and automatic:
            argv.append("--needed")
        if automatic:
            argv.append("--noconfirm")
    argv.extend(packages)
    return argv


def _apt_candidate(policy, requested):
    match = re.search(r"^\s*Candidate:\s+(\S+)", policy, re.MULTILINE)
    if not match or match[1] == "(none)":
        return False
    wanted = requested or match[1]
    in_version = False
    for line in policy.splitlines():
        version = _VERSION_ROW.fullmatch(line)
        if version:
            in_version = version[1] == wanted
        elif in_version and _SOURCE_ROW.match(line):
            return True
    return False


def _repo_query(argv):
    result = run(argv, capture=True, timeout=QUERY_TIMEOUT)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or f"Repository query failed: {argv[0]}")
    return result


def available_packages(packages, *, manager=None) -> set[str]:
    """Return source-backed matches; an unusable index is not an empty result."""
    manager = manager or preferred_manager()
    names = [packages] if isinstance(packages, str) else list(packages)
    _validate_operands(names, manager, "install")
    if not names:
        return set()
    if manager == "apt":
        policy = _repo_query(["apt-cache", "policy"]).stdout
        if not any(_SOURCE_ROW.match(line) for line in policy.splitlines()):
            raise RuntimeError("No configured APT package indexes; refresh your indexes and retry.")
        matches = set()
        for name in names:
            package, _, version = name.partition("=")
            policy = _repo_query(["apt-cache", "policy", "--", package]).stdout
            if _apt_candidate(policy, version):
                matches.add(name)
        return matches
    if manager in ("dnf", "dnf5"):
        result = _repo_query([manager, "--cacheonly", "repoquery", "--available", "--queryformat", "%{name}\\n", *names])
        # Some versions skip an unusable repository and still exit successfully.
        diagnostics = (result.stderr or "") + "\n" + result.stdout
        if re.search(r"error:|(?:ignor(?:ing|ed)|skipping) repositor|failed to|no (?:enabled |available )?repositor|no cache", diagnostics, re.I):
            raise RuntimeError(diagnostics.strip())
        return set(result.stdout.split()) & set(names)
    if manager in _MANAGERS["arch"]:
        return set(_repo_query(["pacman", "-Slq"]).stdout.split()) & set(names)
    raise ValueError(hosts.unsupported_platform_reason())


def _rpm_installed(name):
    result = run(["rpm", "-q", "--", name], capture=True, timeout=QUERY_TIMEOUT)
    if result.returncode not in (0, 1):
        raise RuntimeError(result.stderr or "Could not query the RPM database")
    return result.returncode == 0


def _filter_missing_packages(packages: list[str]) -> list[str]:
    """Filter out packages already satisfied (name or `provides`) via `pacman -T`."""
    if not packages or not shutil.which("pacman"):
        return packages
    targets = [(pkg, pkg.split("/", 1)[1] if "/" in pkg else pkg) for pkg in packages]
    query_names = [q for _, q in targets if q and not q.startswith("-")]
    if not query_names:
        return packages
    result = run(["pacman", "-T", "--", *query_names], capture=True, timeout=QUERY_TIMEOUT)
    if result.returncode == 0:
        return []
    if result.stdout and result.stdout.strip():
        missing = set(result.stdout.splitlines())
        return [pkg for pkg, q in targets if q in missing]
    return packages


def _change(action, packages=(), *, source="repo", manager=None, automatic=True) -> int:
    manager = manager or preferred_manager()
    try:
        names = [packages] if isinstance(packages, str) else list(packages)
        # Validate the entire batch before the first database query or sudo call.
        names = list(dict.fromkeys(names))
        argv = command(action, names, source=source, manager=manager, automatic=automatic)
        if action != "upgrade" and not names:
            return 0
        if action == "install" and manager in ("apt", "dnf", "dnf5"):
            platform = "ubuntu" if manager == "apt" else "fedora"
            if platform == "fedora":
                needed = [n for n in names if not _rpm_installed(n)]
                if "ffmpeg-free" in needed and (shutil.which("ffmpeg") or _rpm_installed("ffmpeg")):
                    needed.remove("ffmpeg-free")
            else:
                installed = hosts.installed_package_names(platform)
                needed = [n for n in names if n not in installed or "=" in n]
            if not needed:
                return 0
            unavailable = set(needed) - available_packages(needed, manager=manager)
            if unavailable:
                raise ValueError("Not available from configured repositories: " + ", ".join(sorted(unavailable)))
            argv = [*argv[:argv.index("--") + 1], *needed]
        elif action == "install" and automatic and manager in _MANAGERS["arch"]:
            missing = _filter_missing_packages(names)
            if not missing:
                return 0
            if len(missing) != len(names):
                argv = command(action, missing, source=source, manager=manager, automatic=automatic)
    except (TypeError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return run(argv).returncode


def install(packages, *, source="repo", manager=None, automatic=True) -> bool:
    if not packages and source == "repo":
        return True
    return _change("install", packages, source=source, manager=manager, automatic=automatic) == 0


def remove(packages, *, source="repo", manager=None, automatic=True) -> bool:
    return _change("remove", packages, source=source, manager=manager, automatic=automatic) == 0


def upgrade(*, manager=None, automatic=True) -> bool:
    return _change("upgrade", manager=manager, automatic=automatic) == 0


def install_flatpaks(app_ids) -> bool:
    if not app_ids:
        return True
    if any(not isinstance(app, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_-]+){2,}", app)
           for app in app_ids):
        print("Invalid Flatpak application ID", file=sys.stderr)
        return False
    if not shutil.which("flatpak"):
        return False
    remote = run(["flatpak", "remote-add", "--system", "--if-not-exists", "flathub", FLATHUB_REMOTE_URL])
    if remote.returncode != 0:
        return False
    return run(["flatpak", "install", "--system", "--noninteractive", "flathub",
                *dict.fromkeys(app_ids)]).returncode == 0


# --- Dependency Detection Probe ---

class DependencyProbe:
    def __init__(self, platform=None):
        self.platform = platform or hosts.current_platform()

    def _query(self, executable, args, timeout):
        if not shutil.which(executable):
            return ""
        result = timed_run([executable, *args], timeout, capture_output=True, text=True,
                           check=False, env={**os.environ, "LC_ALL": "C"})
        return result.stdout if result is not None and result.returncode == 0 else ""

    @cached_property
    def packages(self):
        return hosts.installed_package_names(self.platform)

    @cached_property
    def fonts(self):
        return self._query("fc-list", [":", "family"], 15).lower()

    @cached_property
    def flatpaks(self):
        return set(self._query("flatpak", ["list", "--system", "--app", "--columns=application"], 15).split())

    def _pacman_satisfied(self, name: str) -> bool:
        if not name or name.startswith("-") or not shutil.which("pacman"):
            return False
        result = timed_run(["pacman", "-T", "--", name], 10, capture_output=True, text=True,
                           check=False, env={**os.environ, "LC_ALL": "C"})
        return result is not None and result.returncode == 0

    def installed(self, name: str) -> bool:
        if name in self.packages:
            return True
        if self.platform != "arch":
            return self.platform == "fedora" and name == "ffmpeg-free" and (
                "ffmpeg" in self.packages or bool(shutil.which("ffmpeg"))
            )
        if self._pacman_satisfied(name):
            return True
        if name == "inotify-tools":
            return shutil.which("inotifywait") is not None
        if name in ("python-gobject", "gtk-layer-shell"):
            code = "import gi" if name == "python-gobject" else "import gi; gi.require_version('GtkLayerShell', '0.1')"
            result = timed_run([sys.executable, "-c", code], 10, capture_output=True, check=False)
            return result is not None and result.returncode == 0
        patterns = {"ttf-jetbrains-mono": "jetbrains mono", "ttf-jetbrains-mono-nerd": r"jetbrains.*nerd",
                    "noto-fonts-cjk": r"noto.*cjk", "ttf-material-symbols-variable": r"material symbols"}
        if name in patterns:
            return bool(re.search(patterns[name], self.fonts))
        return shutil.which(name) is not None

    def missing(self, requirements):
        if not requirements.supported:
            return ["unsupported: " + requirements.reason]
        if self.platform == "fedora" and "niri" in requirements.packages_repo:
            problem = hosts.niri_version_problem()
            if problem:
                return ["unsupported: " + problem]
        missing = [name for name in (*requirements.packages_repo, *requirements.packages_aur) if not self.installed(name)]
        if self.platform == "fedora" and "matugen" in requirements.packages_repo and "matugen" not in missing:
            # The 3.1 RPM lacks the wallpaper palette option. Help never runs user template hooks.
            if run(["matugen", "--source-color-index", "0", "image", "--help"], capture=True, timeout=5).returncode:
                missing.append("unsupported: Shell palettes require a matugen build with --source-color-index")
        missing.extend(name for name in requirements.packages_flatpak if name not in self.flatpaks)
        missing.extend("manual: " + name for name in requirements.manual if not hosts.manual_resource_installed(name))
        return missing


def is_dep_installed(cmd: str) -> bool:
    return DependencyProbe().installed(cmd)


def check_all_deps() -> Dict[str, bool]:
    probe = DependencyProbe()
    requirements = hosts.core_requirements(probe.platform)
    if not requirements.supported:
        return {requirements.description()[0]: False}
    names = CORE_DEPS if probe.platform == "arch" else requirements.packages_repo
    return {**{name: probe.installed(name) for name in names},
            **{name: hosts.manual_resource_installed(name) for name in requirements.manual}}


def get_missing_deps() -> List[str]:
    return [dep for dep, installed in check_all_deps().items() if not installed]


def aur_helper_usable() -> Optional[str]:
    return aur_helper()


def ensure_aur_helper(*, auto_confirm: Optional[bool] = None) -> Optional[str]:
    """Bootstrap an AUR helper from official repositories only."""
    if hosts.current_platform() != "arch":
        return None
    helper = aur_helper_usable()
    if helper:
        return helper

    if auto_confirm is False or (auto_confirm is None and not prompt_confirm("aur_bootstrap_prompt", "y")):
        print(msg("aur_bootstrap_skip"))
        return None

    print(msg("aur_bootstrap_start"))
    if not shutil.which("pacman"):
        print(msg("aur_bootstrap_failed"))
        return None

    is_cachyos = Path("/etc/cachyos-release").is_file()
    candidates = ["shelly", "paru"] if is_cachyos else ["paru"]

    for cand in candidates:
        res = run(["pacman", "-Si", cand], capture=True, timeout=QUERY_TIMEOUT)
        if res.returncode == 0:
            print(msg("aur_bootstrap_repo"))
            if install([cand], manager="pacman"):
                helper = aur_helper_usable()
                if helper:
                    print(msg("aur_bootstrap_ok"))
                    return helper

    print(msg("aur_bootstrap_failed"))
    return None


def _pacman_pkg_version(pkg_name: str) -> Optional[str]:
    res = run(["pacman", "-Qi", pkg_name], capture=True, timeout=QUERY_TIMEOUT)
    if res.returncode != 0:
        return None
    for line in res.stdout.splitlines():
        if line.startswith("Version"):
            return line.split(":", 1)[1].strip()
    return ""


def _parse_major_minor(version: str) -> Optional[tuple[int, int]]:
    clean_ver = re.sub(r'^[0-9]+:', '', version)
    clean_ver = re.sub(r'-.*$', '', clean_ver)
    clean_ver = re.sub(r'[^0-9.]', '', clean_ver)
    parts = clean_ver.split(".")
    try:
        major = int(parts[0]) if parts and parts[0].isdigit() else 0
        minor = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
    except ValueError:
        return None
    return major, minor


def probe_mpvpaper_leak() -> Optional[str]:
    """Return installed mpvpaper version if < 1.9 (leak-affected), else None."""
    if hosts.current_platform() != "arch" or not shutil.which("pacman"):
        return None
    if _pacman_pkg_version("mpvpaper-git") is not None:
        return None
    if not shutil.which("mpvpaper"):
        return None
    version = _pacman_pkg_version("mpvpaper")
    if not version:
        return None
    parsed = _parse_major_minor(version)
    if parsed is None:
        return None
    major, minor = parsed
    if major > 1 or (major == 1 and minor >= 9):
        return None
    return version


def check_mpvpaper_leak(*, upgrade_choice: Optional[bool] = None, auto_aur: Optional[bool] = None) -> None:
    """Check mpvpaper version for the OpenGL memory leak bug (< 1.9) and offer upgrade."""
    if hosts.current_platform() != "arch" or not shutil.which("pacman"):
        return
    git_ver = _pacman_pkg_version("mpvpaper-git")
    if git_ver is not None:
        print(msg("mpvpaper_version_ok", f"git ({git_ver or 'unknown'})"))
        return

    if not shutil.which("mpvpaper"):
        return

    print(msg("checking_mpvpaper"))
    version = _pacman_pkg_version("mpvpaper")
    if not version:
        return
    parsed = _parse_major_minor(version)
    if parsed is None:
        return
    major, minor = parsed

    if major > 1 or (major == 1 and minor >= 9):
        print(msg("mpvpaper_version_ok", version))
    else:
        print(msg("mpvpaper_leak_warn", version))
        should_upgrade = (
            upgrade_choice
            if upgrade_choice is not None
            else prompt_confirm("mpvpaper_upgrade_prompt", "n", context=[msg("mpvpaper_leak_warn", version)])
        )
        if should_upgrade:
            mgr = aur_helper_usable()
            if not mgr:
                mgr = ensure_aur_helper(auto_confirm=auto_aur)
            if mgr:
                if install(["mpvpaper-git"], source="aur", manager=mgr):
                    print(msg("mpvpaper_upgrade_done"))
                else:
                    print(msg("err_mpvpaper_git_failed"))
            else:
                print(msg("mpvpaper_upgrade_skip"))
        else:
            print(msg("mpvpaper_upgrade_skip"))


def format_missing_fedora_repos(missing_repos: List[hosts.MissingFedoraRepo]) -> List[str]:
    """Render concise lines listing each missing Fedora repo, affected items, and exact command."""
    lines: List[str] = []
    for repo in missing_repos:
        parts: List[str] = []
        if repo.plugins:
            parts.append(msg("fedora_repo_affected_plugins", ", ".join(repo.plugins)))
        if repo.packages:
            parts.append(msg("fedora_repo_affected_packages", ", ".join(repo.packages)))
        affected = " · ".join(parts) if parts else repo.id
        lines.append(msg("fedora_repo_summary_item", repo.name, repo.id, affected))
        lines.append(msg("fedora_repo_summary_cmd", repo.enable_command))
    return lines


def ensure_fedora_repos(
    packages=(),
    *,
    plugins=None,
    declared_repos=(),
    auto_confirm: Optional[bool] = None,
    already_enabled=(),
    manager: str | None = None,
) -> bool:
    """Prompt before enabling missing Fedora third-party repos (RPM Fusion / Terra).

    Never mutates system repositories silently: ``auto_confirm=True`` is only
    for an explicit prior consent (e.g. TUI preflight), ``auto_confirm=False``
    declines immediately, and interactive CLI prompts default to ``No`` with
    ``destructive=True`` so non-interactive/auto-yes runs never enable repos
    without explicit confirmation.
    """
    if hosts.current_platform() != "fedora":
        return True

    missing_repos = hosts.missing_fedora_repos(
        packages,
        plugins=plugins,
        declared_repos=declared_repos,
        manager=manager,
    )
    if already_enabled:
        skip_ids = {r.strip().lower() for r in already_enabled}
        missing_repos = [r for r in missing_repos if r.id not in skip_ids]
    if not missing_repos:
        return True

    summary_lines = [msg("fedora_repo_missing_header"), *format_missing_fedora_repos(missing_repos)]
    for line in summary_lines:
        print(line)

    if auto_confirm is True:
        confirmed = True
    elif auto_confirm is False:
        confirmed = False
    else:
        confirmed = prompt_confirm(
            "fedora_repo_enable_prompt",
            "n",
            destructive=True,
            context=summary_lines,
        )

    if not confirmed:
        affected = list(dict.fromkeys(
            [*(p for r in missing_repos for p in r.packages), *(u for r in missing_repos for u in r.plugins)]
        )) or [r.id for r in missing_repos]
        print(msg("fedora_repo_enable_declined", ", ".join(affected)), file=sys.stderr)
        return False

    for repo in missing_repos:
        print(msg("fedora_repo_enabling", repo.name, repo.enable_command))
        res = run(list(repo.enable_argv))
        if res.returncode != 0:
            print(msg("fedora_repo_enable_failed", repo.name, repo.enable_command), file=sys.stderr)
            return False
        print(msg("fedora_repo_enabled", repo.name))

    return True


def plugin_package_installer(
    plugin_id: str,
    missing: List[str],
    *,
    auto_aur: Optional[bool] = None,
    auto_fedora_repos: Optional[bool] = None,
    already_enabled_repos=(),
) -> bool:
    """Installer injected into the engine by every surface (CLI/TUI)."""
    from laxland.deploy.catalog import load_plugin

    requirements = hosts.resolve_requirements(load_plugin(plugin_id))
    if not requirements.supported:
        print(requirements.reason, file=sys.stderr)
        return False
    repo = [p for p in missing if p in requirements.packages_repo]
    aur = [p for p in missing if p in requirements.packages_aur]
    flat = [p for p in missing if p in requirements.packages_flatpak]
    blocked = [p for p in missing if p not in (*repo, *aur, *flat)]
    if blocked:
        print(", ".join(blocked), file=sys.stderr)
        return False
    if flat:
        repo = repo + ["flatpak"]
    if repo and hosts.current_platform() == "fedora":
        plugin_reqs = hosts.PackageRequirements(packages_repo=repo, repos=requirements.repos)
        if not ensure_fedora_repos(
            plugins={plugin_id: plugin_reqs},
            auto_confirm=auto_fedora_repos,
            already_enabled=already_enabled_repos,
        ):
            return False
    ok = install(repo) if repo else True
    if aur:
        helper = ensure_aur_helper(auto_confirm=auto_aur)
        if not helper:
            print(msg("aur_skip", ", ".join(aur)), file=sys.stderr)
            return False
        ok = install(aur, source="aur", manager=helper) and ok
    if flat and ok:
        ok = install_flatpaks(flat)
    return bool(ok)


def install_selected_deps(
    selected_deps: List[str],
    *,
    auto_aur: Optional[bool] = None,
    auto_fedora_repos: Optional[bool] = None,
    already_enabled_repos=(),
    upgrade_mpvpaper: Optional[bool] = None,
) -> bool:
    requirements = hosts.core_requirements()
    declared = (*requirements.packages_repo, *requirements.packages_aur, *requirements.manual)
    blocked = [name for name in selected_deps if name not in declared]
    if blocked:
        print(", ".join(blocked), file=sys.stderr)
        return False
    repo_pkgs = [name for name in selected_deps if name in requirements.packages_repo]
    aur_pkgs = [name for name in selected_deps if name in requirements.packages_aur]
    if repo_pkgs and hosts.current_platform() == "fedora":
        if not ensure_fedora_repos(
            repo_pkgs,
            declared_repos=requirements.repos,
            auto_confirm=auto_fedora_repos,
            already_enabled=already_enabled_repos,
        ):
            return False
    ok = install(repo_pkgs)
    if aur_pkgs:
        helper = ensure_aur_helper(auto_confirm=auto_aur)
        if helper:
            ok = install(aur_pkgs, source="aur", manager=helper) and ok
        else:
            print(msg("aur_skip", ", ".join(aur_pkgs)))
            ok = False
    if "mpvpaper" in selected_deps:
        check_mpvpaper_leak(upgrade_choice=upgrade_mpvpaper, auto_aur=auto_aur)
    return ok


def build_dep_checklist(status_map: Dict[str, bool]) -> CheckboxList:
    """Build the shared core-dependency checkbox list for CLI and TUI."""
    entries = []
    manual = hosts.core_requirements().manual
    for dep, is_inst in status_map.items():
        status_tag = msg("installed") if is_inst else msg("missing")
        label = f"{pad_display(dep, 24)} {status_tag}" + (" (manual)" if dep in manual else "")
        entries.append(CheckboxEntry(key=dep, label=label, checked=not is_inst and dep not in manual))
    return CheckboxList("dep_menu_title", entries, hint_key="dep_menu_hint")


def run_dep_menu_loop() -> bool:
    """Open interactive checkbox list for core dependencies."""
    if not sys.stdin.isatty():
        print(msg("interactive_terminal_required"), file=sys.stderr)
        return False

    chk = build_dep_checklist(check_all_deps())
    chosen = chk.run()
    if not chosen:
        return True
    print(msg("installing_selected"))
    return bool(install_selected_deps(chosen))


# --- CLI / FZF Search Adapter ---

def _print_result(result) -> int:
    if result.stdout:
        print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
    if result.stderr:
        print(result.stderr, file=sys.stderr, end="" if result.stderr.endswith("\n") else "\n")
    return result.returncode


def _group_operands(operands, available):
    groups = {"repo": [], "aur": []}
    for operand in operands:
        if operand.startswith(("aur/", "repo/")):
            source, name = operand.split("/", 1)
        else:
            name = operand
            source = "repo" if name in available else "aur"
        if not name or name.startswith("-"):
            return None
        groups[source].append(name)
    return groups


def _run_groups(action, groups, manager) -> int:
    for source, packages in groups.items():
        if not packages:
            continue
        try:
            argv = command(action, packages, source=source, manager=manager)
        except ValueError as error:
            print(str(error), file=sys.stderr)
            return 1
        result = run(argv)
        if result.returncode:
            return result.returncode
    return 0


def search(query: str) -> int:
    parts = query.strip().split(maxsplit=1)
    source = parts[0] if parts and parts[0] in ("aur", "pac", "repo") else "repo"
    keyword = (parts[1] if len(parts) > 1 else "") if parts and parts[0] in ("aur", "pac", "repo") else query.strip()
    platform = hosts.current_platform()
    if platform == "arch" and source == "aur" and not keyword:
        return 0
    manager = "pacman" if platform == "arch" and source == "repo" else preferred_manager()
    if manager == "unsupported":
        print(hosts.unsupported_platform_reason(), file=sys.stderr)
        return 1
    if source == "aur":
        if manager not in ("paru", "yay", "shelly"):
            print("AUR search requires paru, yay or shelly", file=sys.stderr)
            return 1
        if not keyword:
            return 0
        argv = ([manager, "search", "aur", "--json", "--", keyword] if manager == "shelly"
                else [manager, "-Ssq", "--aur", "--", keyword])
        result = run(argv, capture=True, timeout=QUERY_TIMEOUT)
        if result.returncode:
            return _print_result(result)
        if manager == "shelly":
            try:
                data = json.loads(result.stdout)
                if not isinstance(data, list):
                    raise ValueError("Expected an array")
                entries = data
                names = [entry["Name"] for entry in entries]
                if not all(isinstance(name, str) and name and not any(c.isspace() for c in name) for name in names):
                    raise ValueError("Invalid package name")
            except (ValueError, KeyError, TypeError):
                print("Invalid package search response from Shelly", file=sys.stderr)
                return 1
        else:
            names = result.stdout.splitlines()
        tag = "AUR"
    elif manager == "apt":
        result = run(["apt-cache", "search", "--names-only", "--", keyword], capture=True, timeout=QUERY_TIMEOUT)
        if result.returncode:
            return _print_result(result)
        names = [line.split()[0] for line in result.stdout.splitlines() if line.strip()]
        tag = "APT"
    elif manager in ("dnf", "dnf5"):
        if not keyword:
            return 0
        result = run([manager, "--cacheonly", "search", "--", keyword], capture=True, timeout=QUERY_TIMEOUT)
        if result.returncode:
            return _print_result(result)
        # DNF prints match headings and descriptions alongside name.arch rows.
        rows = re.finditer(r"^\s*([\w.+-]+)\.(?:noarch|[a-z0-9_]+)(?=[:\s]|$)", result.stdout, re.M)
        names = [match[1] for match in rows]
        tag = "DNF"
    else:
        result = run(["pacman", "-Slq"], capture=True, timeout=QUERY_TIMEOUT)
        if result.returncode:
            return _print_result(result)
        names = [name for name in result.stdout.splitlines() if keyword.casefold() in name.casefold()]
        tag = "PAC"
    for name in dict.fromkeys(names):
        print(f"[{tag}] {name}")
    return 0


def info(name: str, *, manager=None) -> int:
    manager = manager or preferred_manager()
    try:
        _validate_operands([name], manager, "info")
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    if manager == "apt":
        result = run(["apt-cache", "show", "--", name], capture=True, timeout=QUERY_TIMEOUT)
        if result.returncode:
            result = run(["dpkg-query", "-s", "--", name], capture=True, timeout=QUERY_TIMEOUT)
        return _print_result(result)
    if manager in ("dnf", "dnf5"):
        result = run(["rpm", "-qi", "--", name], capture=True, timeout=QUERY_TIMEOUT)
        if result.returncode:
            result = run([manager, "--cacheonly", "info", "--", name], capture=True, timeout=QUERY_TIMEOUT)
        return _print_result(result)
    if manager == "unsupported":
        return 1
    local = run(["pacman", "-Si", "--", name], capture=True, timeout=QUERY_TIMEOUT)
    if local.returncode == 0:
        return _print_result(local)
    installed = run(["pacman", "-Qi", "--", name], capture=True, timeout=QUERY_TIMEOUT)
    if installed.returncode == 0:
        return _print_result(installed)
    if manager == "pacman":
        return _print_result(local)
    argv = (["shelly", "search", "aur", "--detail", name] if manager == "shelly"
            else [manager, "-Si", "--", name])
    return _print_result(run(argv, capture=True, timeout=QUERY_TIMEOUT))


def main(args: list[str]) -> int:
    if not args or args[0] not in ("install", "upgrade", "remove", "search", "info", "installed"):
        print("pkg: expected install, upgrade, remove, search, info or installed", file=sys.stderr)
        return 2
    action, *operands = args
    if action == "search":
        return search(" ".join(operands))
    manager = "pacman" if action == "installed" and hosts.current_platform() == "arch" else preferred_manager()
    if manager == "unsupported":
        print(hosts.unsupported_platform_reason(), file=sys.stderr)
        return 1
    if action == "installed":
        if manager in ("apt", "dnf", "dnf5"):
            for name in sorted(hosts.installed_package_names("ubuntu" if manager == "apt" else "fedora")):
                if all(word.casefold() in name.casefold() for word in operands):
                    print(name)
            return 0
        result = run(["pacman", "-Qq"], capture=True, timeout=QUERY_TIMEOUT)
        if result.returncode == 0 and operands:
            result.stdout = "".join(name + "\n" for name in result.stdout.splitlines()
                                    if all(word.casefold() in name.casefold() for word in operands))
        return _print_result(result)
    if action == "info":
        return info(operands[0], manager=manager) if len(operands) == 1 else 2
    if manager in ("apt", "dnf", "dnf5"):
        if action != "upgrade" and not operands:
            return 2
        if any(p.startswith("aur/") for p in operands):
            print("AUR packages require Arch", file=sys.stderr)
            return 1
        names = [p.removeprefix("repo/") for p in operands]
        return _change(action, names, manager=manager, automatic=False)
    if action in ("install", "remove") and (not operands or any(p.startswith("-") for p in operands)):
        return 2
    if action != "install":
        if action == "remove" and manager == "shelly":
            repo = run(["pacman", "-Slq"], capture=True, timeout=QUERY_TIMEOUT)
            if repo.returncode:
                return _print_result(repo)
            groups = _group_operands(operands, set(repo.stdout.splitlines()))
            if groups is None:
                return 2
            return _run_groups("remove", groups, manager)
        return _change(action, operands, manager=manager, automatic=False)

    repo = run(["pacman", "-Slq"], capture=True, timeout=QUERY_TIMEOUT)
    if repo.returncode:
        return _print_result(repo)
    groups = _group_operands(operands, set(repo.stdout.splitlines()))
    if groups is None:
        return 2
    return _run_groups("install", groups, manager)
