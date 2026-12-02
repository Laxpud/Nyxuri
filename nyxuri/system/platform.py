"""Native package databases and the resources each desktop needs."""

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from nyxuri.system.env import AUR_DEPS, CORE_DEPS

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
    return PackageRequirements(list(override.get("packages", [])), [],
                               list(override.get("packages_flatpak", item.packages_flatpak)),
                               list(override.get("manual", [])), reason=override.get("reason", ""))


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


def shell_runtime_requirements(platform: str | None = None) -> PackageRequirements:
    platform = platform or current_platform()
    symbols = ["Material Symbols Rounded", "Material Symbols Outlined"]
    if platform == "arch":
        return PackageRequirements(["quickshell", "qt6-5compat"])
    if platform == "ubuntu":
        return PackageRequirements([
            "quickshell", "matugen", "jq", "qml6-module-qtquick-controls", "qml6-module-qtquick-effects",
            "qml6-module-qtquick-layouts", "qml6-module-qtcore", "qml6-module-qt-labs-folderlistmodel",
            "qml6-module-qt5compat-graphicaleffects",
        ], manual=symbols)
    if platform == "fedora":
        return PackageRequirements([
            "quickshell", "matugen", "qt6-qtdeclarative", "qt6-qt5compat", "qt6-qtimageformats",
            "qt6-qtwayland", "jq", "fontconfig",
        ], manual=symbols)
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
