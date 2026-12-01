"""Private receipts distinguish the icon hook's last writes from a user's replacements."""
import base64
import fcntl
import hashlib
import json
import os
from contextlib import contextmanager, suppress
from pathlib import Path
import secrets
import stat
import tempfile


ROOT = Path.home() / '.local/state/nyxuri/icons/laxpud-icons'


def regular(path):
    return path.resolve() == path and path.is_file()


def identity(path):
    if path.parent.resolve() != path.parent:
        return 'foreign'
    if path.is_symlink():
        return 'link:' + os.readlink(path)
    if path.is_file():
        with path.open('rb') as f:
            return hashlib.file_digest(f, 'sha256').hexdigest()
    return 'foreign' if path.exists() else None


def publish(path, data, mode=0o600, *, link=False, replace=True):
    """Publish a complete leaf; on first install a racing foreign file wins."""
    if path.parent.resolve() != path.parent:
        raise OSError(f'Symlink in output path: {path}')
    path.parent.mkdir(parents=True, exist_ok=True)
    if link:
        temporary = path.with_name('.nyxuri-' + secrets.token_hex(12))
        temporary.symlink_to(data)
    else:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            temporary = Path(f.name)
            f.write(data)
            os.fchmod(f.fileno(), mode)
    try:
        if replace:
            os.replace(temporary, path)
        else:
            os.link(temporary, path, follow_symlinks=False)
    finally:
        temporary.unlink(missing_ok=True)


class IconFiles:
    def __init__(self):
        self.path = ROOT / 'files.json'
        if self.path.is_symlink() or (self.path.exists() and not regular(self.path)):
            raise ValueError('Unsafe icon receipt')
        self.data = json.loads(self.path.read_bytes()) if self.path.exists() else {'files': {}}
        self.files = self.data['files']
        if not isinstance(self.files, dict):
            raise ValueError('Invalid icon receipt')

    def save(self):
        publish(self.path, json.dumps(self.data, sort_keys=True).encode())

    def put(self, path, data, mode=0o644, *, link=False, niri_slot=False):
        key = str(path.relative_to(Path.home()))
        before = identity(path)
        expected = self.files.get(key)
        desired = 'link:' + data if link else hashlib.sha256(data).hexdigest()
        if before is not None and (expected is None or before != expected):
            # Only a blank/comment-only Niri include is a vacant slot. Keep its
            # exact bytes and mode; substantive config and all foreign icons win.
            if not (niri_slot and expected is None and regular(path)):
                return False
            original = path.read_bytes()
            if any(line.strip() and not line.lstrip().startswith(b'//') for line in original.splitlines()):
                return False
            self.data['niri_original'] = [base64.b64encode(original).decode(), stat.S_IMODE(path.stat().st_mode)]
            # Persist the original before placing the session include, even if
            # the hook is interrupted between replacement and the final save.
            self.files[key] = desired
            self.save()
        if before != desired:
            publish(path, data, mode, link=link, replace=before is not None)
        self.files[key] = desired
        return True

    def withdraw(self, path, *, niri_slot=False):
        key = str(path.relative_to(Path.home()))
        expected = self.files.get(key)
        if expected is None:
            return
        original = self.data.get('niri_original') if niri_slot else None
        if identity(path) == expected:
            if original is None:
                path.unlink()
            else:
                publish(path, base64.b64decode(original[0], validate=True), original[1])
        elif original is not None:
            # The user edited the live slot: leave it and their pre-install copy intact.
            backup = ROOT / 'original-icons.kdl'
            if backup.exists() or backup.is_symlink():
                backup = ROOT / f'original-{secrets.token_hex(6)}-icons.kdl'
            publish(backup, base64.b64decode(original[0], validate=True), replace=False)
            print(f'[i] Retained edited {path}; original slot saved at {backup}')
        self.files.pop(key)
        if niri_slot:
            self.data.pop('niri_original', None)


@contextmanager
def locked(create=False):
    """A callback queued before off must neither recreate state nor use a retired lock."""
    lock = ROOT / 'lock'
    while True:
        if ROOT.resolve() != ROOT:
            raise ValueError(f'Unsafe icon state directory: {ROOT}')
        if create:
            ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
            if ROOT.stat().st_uid != os.getuid():
                raise ValueError(f'Foreign icon state directory: {ROOT}')
            ROOT.chmod(0o700)
        try:
            fd = os.open(lock, os.O_RDWR | os.O_NOFOLLOW | (os.O_CREAT if create else 0), 0o600)
        except FileNotFoundError:
            if create:
                continue
            yield None
            return
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            if not lock.exists() or not os.path.samestat(os.fstat(fd), lock.lstat()):
                continue
            state = IconFiles()
            try:
                yield state
            finally:
                if state.data.get('generation') or state.files:
                    state.save()
                else:
                    state.path.unlink(missing_ok=True)
                    lock.unlink()
                    for directory in (ROOT, ROOT.parent):
                        with suppress(OSError):
                            directory.rmdir()
            return
        finally:
            os.close(fd)
