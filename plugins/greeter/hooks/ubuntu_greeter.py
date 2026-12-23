"""Ubuntu owns the greetd session; this hook owns only boot selection and its polkit rule."""
import subprocess
import sys
from pathlib import Path

from laxland.system.env import GREETER_DM_STATE, GREETER_POLKIT_RULE
from laxland.system.greeter import read_root_file, ubuntu_display_manager, ubuntu_greeter_error
from laxland.system.i18n import msg

MANAGERS = {"greetd", "gdm3", "gdm", "sddm", "lightdm", "ly"}
RULE = '''polkit.addRule(function(action, subject) {
    if (action.id == "org.noctalia.greeter.sync-appearance" &&
        subject.local && subject.active && subject.isInGroup("sudo")) {
        return polkit.Result.YES;
    }
});
'''


def _read(path):
    ok, content = read_root_file(path)
    if not ok:
        raise ValueError(f"Cannot read {path} with sudo")
    return content


def _origin():
    record = _read(GREETER_DM_STATE)
    if record is not None and record.strip() not in MANAGERS | {"none"}:
        raise ValueError(msg("greeter_dm_record_invalid"))
    return record.strip() if record is not None else None


def _selected():
    manager = ubuntu_display_manager()
    if manager is not None and manager not in MANAGERS:
        raise ValueError(f"Unrecognized display manager: {manager}")
    return manager or "none"


def _select(wanted):
    current = _selected()
    if current == wanted:
        return
    # Never pass --now: only the selection for the next boot should change.
    if current != "none":
        _sudo("systemctl", "disable", current)
    if wanted != "none":
        _sudo("systemctl", "enable", "--force", wanted)
    if _selected() != wanted:
        raise ValueError(f"Display manager did not switch to {wanted}")


def _sudo(*args):
    subprocess.run(["sudo", *map(str, args)], check=True)


def _restore_rule(backup, original):
    if original is None:
        _sudo("rm", "-f", "--", GREETER_POLKIT_RULE)
    else:
        _sudo("mv", "-T", "--", backup, GREETER_POLKIT_RULE)


def activate(write_file):
    try:
        error = ubuntu_greeter_error()
        if error:
            print(msg("greeter_package_invalid", error), file=sys.stderr)
            return 1
        before, recorded = _selected(), _origin()
        rule = _read(GREETER_POLKIT_RULE)
        backup = Path(f"{GREETER_POLKIT_RULE}.laxland.bak")
        saved = _read(backup)
        if recorded is not None:
            if rule == RULE and before == "greetd":
                return 0  # A replay must not back up our own rule or replace the true origin.
            raise ValueError("Greeter state changed since activation; restore it before retrying")
        if saved is not None:
            raise ValueError(f"Refusing to adopt an existing backup: {backup}")
        if rule is not None:
            _sudo("cp", "--preserve=all", "-nT", "--", GREETER_POLKIT_RULE, backup)
        rule_attempted = switch_attempted = False
        try:
            if not write_file(before + "\n", GREETER_DM_STATE, "600"):
                raise ValueError(f"Cannot write {GREETER_DM_STATE}")
            rule_attempted = True
            if not write_file(RULE, GREETER_POLKIT_RULE):
                raise ValueError(f"Cannot write {GREETER_POLKIT_RULE}")
            switch_attempted = True
            _select("greetd")
        except (OSError, ValueError, subprocess.SubprocessError):
            # Keep recovery material until the previous manager and rule have both been restored.
            if switch_attempted:
                _select(before)
            if rule_attempted:
                _restore_rule(backup, rule)
            elif rule is not None:
                _sudo("rm", "-f", "--", backup)
            _sudo("rm", "-f", "--", GREETER_DM_STATE)
            raise
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(msg("greeter_cmd_failed", str(exc)), file=sys.stderr)
        return 1
    print(msg("greeter_reboot_hint"))
    return 0


def deactivate():
    try:
        recorded, before = _origin(), _selected()
        if recorded is None or before not in {recorded, "greetd", "none"}:
            raise ValueError(msg("greeter_dm_record_invalid"))
        backup = Path(f"{GREETER_POLKIT_RULE}.laxland.bak")
        rule, saved = _read(GREETER_POLKIT_RULE), _read(backup)
        if rule != RULE:
            if before == recorded and saved is None:
                # Restoration finished but removing the record failed. Never touch the restored rule on retry.
                _sudo("rm", "-f", "--", GREETER_DM_STATE)
                return 0
            raise ValueError(f"Keeping changed rule and recovery record: {GREETER_POLKIT_RULE}")
        try:
            _select(recorded)
            _restore_rule(backup, saved)
        except (OSError, ValueError, subprocess.SubprocessError):
            _select(before)
            raise
        _sudo("rm", "-f", "--", GREETER_DM_STATE)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(msg("greeter_cmd_failed", str(exc)), file=sys.stderr)
        return 1
    print(msg("greeter_uninstall_polkit_restored" if saved is not None else "greeter_uninstall_polkit"))
    return 0
