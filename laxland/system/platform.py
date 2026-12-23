"""Native package databases and the resources each desktop needs."""

import json
import os
import re
import shlex
import shutil
import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from laxland.system.env import AUR_DEPS, CORE_DEPS

_OS_RELEASE = Path("/etc/os-release")
_ATOMIC_VARIANTS = {
    "silverblue", "kinoite", "sericea", "onyx", "sway-atomic", "budgie-atomic",
    "cosmic-atomic", "iot", "coreos",
}
_FEDORA_MIN_RELEASE = 44
_FEDORA_SCOPE = f"Use a maintained, mutable Fedora {_FEDORA_MIN_RELEASE}+ release with dnf/dnf5."
_FONTS = {"JetBrainsMono Nerd Font", "Material Symbols Rounded", "Material Symbols Outlined"}
_NIRI_NOTE = "The shipped configuration requires niri >= 26.04. Update niri from Fedora updates."


def _os_release() -> dict[str, str]:
    values = {}
    try:
        for line in _OS_RELEASE.read_text(encoding="utf-8").splitlines():
            key, separator, value = line.partition("=")
            if separator and key in {"ID", "ID_LIKE", "VARIANT_ID", "VERSION_ID", "RELEASE_TYPE"}:
                values[key] = value.strip().strip('"').strip("'").lower()
    except OSError:
        pass
    return values


def _query(argv, timeout=30):
    try:
        return subprocess.run(argv, timeout=timeout, capture_output=True, text=True, check=False,
                              env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired):
        return None


def _output(argv, timeout=30) -> str:
    result = _query(argv, timeout)
    return result.stdout if result is not None and result.returncode == 0 else ""


def _immutable_fedora(release) -> bool:
    if Path("/run/ostree-booted").exists() or release.get("VARIANT_ID") in _ATOMIC_VARIANTS:
        return True
    if shutil.which("bootc"):
        try:
            status = json.loads(_output(["bootc", "status", "--json"], 5))
        except ValueError:
            return False
        if isinstance(status, dict) and isinstance(status.get("status"), dict):
            return status["status"].get("booted") is not None
    return False


def _fedora_problem(release) -> str:
    if _immutable_fedora(release):
        return f"Fedora rpm-ostree or bootc systems are not supported. {_FEDORA_SCOPE}"
    # Rawhide also has a numeric VERSION_ID; it is not a maintained release.
    if release.get("RELEASE_TYPE", "stable") != "stable":
        return f"Fedora prereleases are not supported. {_FEDORA_SCOPE}"
    version = release.get("VERSION_ID", "")
    try:
        major = int(version)
    except ValueError:
        major = None
    if major is None or str(major) != version:
        return f"Fedora VERSION_ID is missing or not a release number. {_FEDORA_SCOPE}"
    if major < _FEDORA_MIN_RELEASE:
        return f"Fedora {major} is end of life. {_FEDORA_SCOPE}"
    return ""


def current_platform() -> str:
    release = _os_release()
    distro_id = release.get("ID", "")
    id_like = release.get("ID_LIKE", "").split()
    if distro_id == "fedora":
        return "unsupported" if _fedora_problem(release) else "fedora"
    if distro_id in {"ubuntu", "kubuntu", "xubuntu", "lubuntu", "ubuntustudio"} or "ubuntu" in id_like:
        return "ubuntu"
    if distro_id in {"arch", "cachyos"} or "arch" in id_like or Path("/etc/cachyos-release").exists():
        return "arch"
    # An incidental pacman on another distribution does not select Arch.
    if not distro_id and shutil.which("pacman"):
        return "arch"
    return "unsupported"


def unsupported_platform_reason() -> str:
    release = _os_release()
    if release.get("ID") == "fedora":
        return _fedora_problem(release) or _FEDORA_SCOPE
    return f"Supported platforms: Arch, Ubuntu and maintained mutable Fedora {_FEDORA_MIN_RELEASE}+."


def dnf_command() -> str:
    return "dnf5" if not shutil.which("dnf") and shutil.which("dnf5") else "dnf"


@dataclass(frozen=True)
class FedoraRepoSpec:
    id: str
    name: str
    summary_zh: str
    summary_en: str


@dataclass(frozen=True)
class MissingFedoraRepo:
    spec: FedoraRepoSpec
    packages: tuple[str, ...]
    plugins: tuple[str, ...]
    enable_argv: tuple[str, ...]
    enable_command: str

    @property
    def id(self) -> str:
        return self.spec.id

    @property
    def name(self) -> str:
        return self.spec.name


FEDORA_REPOS: dict[str, FedoraRepoSpec] = {
    "rpmfusion-free": FedoraRepoSpec(
        id="rpmfusion-free",
        name="RPM Fusion Free",
        summary_zh="多媒体编解码、mpv 与视频缩略图组件",
        summary_en="multimedia codecs, mpv, and video thumbnailers",
    ),
    "rpmfusion-nonfree": FedoraRepoSpec(
        id="rpmfusion-nonfree",
        name="RPM Fusion Nonfree",
        summary_zh="受限多媒体与非自由硬件组件",
        summary_en="nonfree multimedia and hardware packages",
    ),
    "terra": FedoraRepoSpec(
        id="terra",
        name="Terra (Fyra Labs)",
        summary_zh="Fedora 官方源与 RPM Fusion 未收录的桌面组件",
        summary_en="desktop packages missing from Fedora official repos and RPM Fusion",
    ),
}
FEDORA_REPO_IDS: tuple[str, ...] = tuple(FEDORA_REPOS)

# Layered Fedora package -> third-party repo mapping:
# Fedora official repos come first; multimedia/codecs/thumbnailers use RPM Fusion;
# remaining desktop packages absent from Fedora official & RPM Fusion use Terra.
FEDORA_PACKAGE_REPOS: dict[str, str] = {
    "ffmpeg": "rpmfusion-free",
    "ffmpeg-libs": "rpmfusion-free",
    "ffmpegthumbnailer": "rpmfusion-free",
    "libavcodec-freeworld": "rpmfusion-free",
    "mpv": "rpmfusion-free",
    "mpv-mpris": "rpmfusion-free",
    "vlc": "rpmfusion-free",
    "mangowm": "terra",
    "matugen": "terra",
    "noctalia": "terra",
    "noctalia-greeter": "terra",
    "noctalia-shell": "terra",
    "quickshell": "terra",
    "starship": "terra",
}

_DNF_REPOLIST_SKIP_PREFIXES = (
    "updating",
    "repositories loaded",
    "last metadata",
    "warning:",
    "error:",
    "failed",
    "loaded plugins:",
)


def fedora_release_version() -> str:
    """Return numeric Fedora VERSION_ID (e.g. '44') from /etc/os-release, or ''."""
    release = _os_release()
    if release.get("ID") != "fedora":
        return ""
    version = release.get("VERSION_ID", "")
    return version if version.isdigit() else ""


def fedora_repo_enable_argv(
    repo_id: str,
    *,
    release_version: str | None = None,
    manager: str | None = None,
) -> list[str]:
    """Build exact, shell-free argv to enable a supported Fedora third-party repo."""
    if repo_id not in FEDORA_REPOS:
        raise ValueError(f"Unknown Fedora repository: {repo_id}")
    version = fedora_release_version() if release_version is None else str(release_version).strip()
    if not version.isdigit():
        raise ValueError("Fedora VERSION_ID is missing or not a numeric release version.")
    dnf = manager or dnf_command()
    if repo_id == "rpmfusion-free":
        return [
            "sudo", dnf, "install", "-y",
            f"https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-{version}.noarch.rpm",
        ]
    if repo_id == "rpmfusion-nonfree":
        return [
            "sudo", dnf, "install", "-y",
            f"https://mirrors.rpmfusion.org/nonfree/fedora/rpmfusion-nonfree-release-{version}.noarch.rpm",
        ]
    if repo_id == "terra":
        return [
            "sudo", dnf, "install", "-y", "--nogpgcheck", "--repofrompath",
            f"terra,https://repos.fyralabs.com/terra{version}", "terra-release",
        ]
    raise ValueError(f"Unknown Fedora repository: {repo_id}")


def parse_dnf_repolist(output: str) -> set[str]:
    """Parse enabled repo IDs from ``dnf repolist --enabled`` stdout."""
    lines = output.splitlines()
    start = 0
    for idx, line in enumerate(lines):
        if line.strip().lower().startswith("repo id"):
            start = idx + 1
            break
    repos: set[str] = set()
    for line in lines[start:]:
        stripped = line.strip()
        if not stripped:
            continue
        lower = stripped.lower()
        if any(lower.startswith(prefix) for prefix in _DNF_REPOLIST_SKIP_PREFIXES):
            continue
        repo_id = stripped.split()[0].lower()
        if re.fullmatch(r"[a-z0-9][a-z0-9._+-]*", repo_id):
            repos.add(repo_id)
    return repos


def enabled_fedora_repos(*, manager: str | None = None) -> set[str]:
    """Read-only probe of enabled DNF repositories."""
    dnf = manager or dnf_command()
    return parse_dnf_repolist(_output([dnf, "repolist", "--enabled"], 15))


def installed_package_names(platform: str | None = None) -> set[str]:
    platform = platform or current_platform()
    if platform == "arch":
        return set(_output(["pacman", "-Qq"]).split())
    if platform == "fedora":
        return set(_output(["rpm", "-qa", "--qf", "%{NAME}\\n"]).split())
    if platform != "ubuntu":
        return set()
    output = _output(["dpkg-query", "-W", "-f=${db:Status-Abbrev} ${binary:Package}\\n"])
    native = _output(["dpkg", "--print-architecture"], 5).strip()
    names = set()
    for line in output.splitlines():
        fields = line.split()
        if len(fields) != 2 or fields[0] != "ii":
            continue
        name = fields[1]
        names.add(name)
        base, sep, arch = name.partition(":")
        if sep and native and arch == native:
            names.add(base)
    return names


@dataclass(frozen=True)
class PackageRequirements:
    packages_repo: list[str] = field(default_factory=list)
    packages_aur: list[str] = field(default_factory=list)
    packages_flatpak: list[str] = field(default_factory=list)
    manual: list[str] = field(default_factory=list)
    supported: bool = True
    reason: str = ""
    repos: tuple[str, ...] = ()

    def description(self) -> list[str]:
        if not self.supported:
            return [f"unsupported: {self.reason}"]
        return [*self.packages_repo, *self.packages_aur, *self.packages_flatpak,
                *(f"manual: {name}" for name in self.manual)]


def resolve_requirements(item, platform: str | None = None) -> PackageRequirements:
    platform = platform or current_platform()
    if platform == "arch":
        return PackageRequirements(list(item.packages_repo), list(item.packages_aur), list(item.packages_flatpak))
    if platform not in {"ubuntu", "fedora"}:
        return PackageRequirements(supported=False, reason=unsupported_platform_reason())
    name = getattr(item, "id", None) or getattr(item, "name", "plugin")
    override = getattr(item, "platforms", {}).get(platform)
    # A state-only Shell plugin with no package declarations has no supply step.
    if override is None and getattr(item, "is_runtime", False) and not (item.packages_repo or item.packages_aur or item.packages_flatpak):
        return PackageRequirements()
    if override is None or (override.get("supported", True) and
                            not {"packages", "packages_flatpak", "manual"}.intersection(override)):
        return PackageRequirements(supported=False, reason=f"{name}: no {platform} package mapping declared")
    if not override.get("supported", True):
        return PackageRequirements(supported=False, reason=override.get("reason") or f"{name} is not supported on {platform}")
    repos = tuple(dict.fromkeys(override.get("repos", ()))) if platform == "fedora" else ()
    return PackageRequirements(list(override.get("packages", [])), [],
                               list(override.get("packages_flatpak", item.packages_flatpak)),
                               list(override.get("manual", [])), reason=override.get("reason", ""),
                               repos=repos)


def required_fedora_repos(
    packages: Iterable[str] = (),
    *,
    plugins: Mapping[str, PackageRequirements | Iterable[str]] | None = None,
    declared_repos: Iterable[str] = (),
) -> dict[str, tuple[tuple[str, ...], tuple[str, ...]]]:
    """Map required Fedora third-party repo IDs to ``(packages, plugins)``."""
    repo_pkgs: dict[str, list[str]] = {}
    repo_plugins: dict[str, list[str]] = {}

    def _record(repo_id: str, pkg: str | None = None, plugin_id: str | None = None) -> None:
        if repo_id not in FEDORA_REPOS:
            return
        pkgs_list = repo_pkgs.setdefault(repo_id, [])
        plugs_list = repo_plugins.setdefault(repo_id, [])
        if pkg and pkg not in pkgs_list:
            pkgs_list.append(pkg)
        if plugin_id and plugin_id not in plugs_list:
            plugs_list.append(plugin_id)

    standalone = list(dict.fromkeys(packages))
    for pkg in standalone:
        mapped = FEDORA_PACKAGE_REPOS.get(pkg)
        if mapped:
            _record(mapped, pkg=pkg)

    for repo_id in declared_repos:
        if repo_id not in FEDORA_REPOS:
            continue
        _record(repo_id)
        matched_any = any(FEDORA_PACKAGE_REPOS.get(p) == repo_id for p in standalone)
        if not matched_any:
            for pkg in standalone:
                if pkg not in FEDORA_PACKAGE_REPOS:
                    _record(repo_id, pkg=pkg)

    for plugin_id, entry in (plugins or {}).items():
        if isinstance(entry, PackageRequirements):
            if not entry.supported:
                continue
            plugin_pkgs = list(dict.fromkeys(entry.packages_repo))
            plugin_declared = tuple(r for r in entry.repos if r in FEDORA_REPOS)
        else:
            plugin_pkgs = list(dict.fromkeys(entry))
            plugin_declared = ()
        if not plugin_pkgs and not plugin_declared:
            continue

        matched_repos: set[str] = set()
        for pkg in plugin_pkgs:
            mapped = FEDORA_PACKAGE_REPOS.get(pkg)
            if mapped:
                matched_repos.add(mapped)
                _record(mapped, pkg=pkg, plugin_id=plugin_id)

        for repo_id in plugin_declared:
            _record(repo_id, plugin_id=plugin_id)
            if repo_id not in matched_repos:
                for pkg in plugin_pkgs:
                    if pkg not in FEDORA_PACKAGE_REPOS:
                        _record(repo_id, pkg=pkg, plugin_id=plugin_id)

    return {
        repo_id: (tuple(repo_pkgs.get(repo_id, ())), tuple(repo_plugins.get(repo_id, ())))
        for repo_id in FEDORA_REPO_IDS
        if repo_id in repo_pkgs or repo_id in repo_plugins
    }


def missing_fedora_repos(
    packages: Iterable[str] = (),
    *,
    plugins: Mapping[str, PackageRequirements | Iterable[str]] | None = None,
    declared_repos: Iterable[str] = (),
    enabled: Iterable[str] | None = None,
    release_version: str | None = None,
    manager: str | None = None,
) -> list[MissingFedoraRepo]:
    """Return missing Fedora third-party repos needed for the given packages/plugins."""
    required = required_fedora_repos(packages, plugins=plugins, declared_repos=declared_repos)
    if not required:
        return []
    enabled_set = (
        {r.strip().lower() for r in enabled}
        if enabled is not None
        else enabled_fedora_repos(manager=manager)
    )
    missing: list[MissingFedoraRepo] = []
    for repo_id, (pkgs, plugs) in required.items():
        if repo_id in enabled_set:
            continue
        argv = tuple(fedora_repo_enable_argv(repo_id, release_version=release_version, manager=manager))
        missing.append(MissingFedoraRepo(
            spec=FEDORA_REPOS[repo_id],
            packages=pkgs,
            plugins=plugs,
            enable_argv=argv,
            enable_command=shlex.join(argv),
        ))
    return missing


def supply_blocked(missing: list[str]) -> bool:
    return any(name.startswith(("manual: ", "unsupported: ")) for name in missing)


def core_requirements(platform: str | None = None) -> PackageRequirements:
    platform = platform or current_platform()
    if platform == "arch":
        return PackageRequirements([n for n in CORE_DEPS if n not in AUR_DEPS], list(AUR_DEPS))
    if platform == "ubuntu":
        return PackageRequirements([
            "wlsunset", "fish", "starship", "kitty", "fastfetch", "eza", "ffmpeg", "jq", "tmux",
            "inotify-tools", "fzf", "fonts-jetbrains-mono", "fonts-noto-cjk", "qt6-image-formats-plugins", "cliphist",
        ], manual=["JetBrainsMono Nerd Font"])
    if platform == "fedora":
        return PackageRequirements([
            "wlsunset", "fish", "kitty", "fastfetch", "eza", "ffmpeg-free", "jq", "tmux", "inotify-tools",
            "fzf", "jetbrains-mono-fonts", "google-noto-sans-cjk-vf-fonts", "qt6-qtimageformats", "cliphist",
        ], manual=["starship", "JetBrainsMono Nerd Font"])
    return PackageRequirements(supported=False, reason=unsupported_platform_reason())


def manual_resource_installed(name: str) -> bool:
    if name in _FONTS:
        # fc-match silently substitutes another family when the requested font is absent.
        return any(name.casefold() == family.strip().casefold()
                   for line in _output(["fc-list", ":", "family"], 15).splitlines() for family in line.split(","))
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    if name == "rime-ice":
        return any((root / "rime_ice.schema.yaml").is_file()
                   for root in (Path("/usr/share/rime-data"), data / "fcitx5/rime"))
    if name == "adw-gtk3":
        return any((root / theme).is_dir() for root in
                   (Path("/usr/share/themes"), data / "themes", Path.home() / ".themes")
                   for theme in ("adw-gtk3", "adw-gtk3-dark"))
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+_-]*", name):
        return False
    return bool(shutil.which(name) or shutil.which(name, path=f"/usr/bin:{Path.home() / '.local/bin'}"))


def niri_version_problem() -> str:
    if shutil.which("niri"):
        version = re.search(r"\b(\d+)\.(\d+)\b", _output(["niri", "--version"], 5))
        if version and tuple(map(int, version.groups())) < (26, 4):
            return _NIRI_NOTE
    return ""


def check_niri_config_compat(config_path: Path) -> str:
    """Return the validator diagnostic, or an empty string when no check fails."""
    if not shutil.which("niri"):
        return ""
    result = _query(["niri", "validate", "-c", str(config_path)], 15)
    if result is None or result.returncode:
        detail = (result.stderr or result.stdout).strip() if result is not None else "validation timed out"
        return f"{_NIRI_NOTE} {detail}"
    return niri_version_problem()
