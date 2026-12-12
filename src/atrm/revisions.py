"""Byte-bound local observations. References are evidence, never permission grants."""

import asyncio
import fcntl
import hashlib
import os
import shutil
import stat
import tempfile
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path


def digest(content):
    return hashlib.sha256(content).hexdigest()


class LocalRevisions:
    def __init__(self, workspace, scope=lambda: None):
        self.root = Path(workspace).resolve()
        self.scope = scope

    def path(self, name):
        given = Path(name)
        # Legacy canonicalization: benign internal parents (notes/../a.txt) resolve normally;
        # explicit hidden names, resolved hidden targets and escapes are refused.
        if any(part.startswith('.') and part not in ('.', '..') for part in given.parts):
            raise ValueError('Hidden paths are not accessible')
        target = (self.root / given).resolve()
        if not target.is_relative_to(self.root):
            raise ValueError('Path escapes workspace')
        if any(part.startswith('.') for part in target.relative_to(self.root).parts):
            raise ValueError('Hidden paths are not accessible')
        return target

    def identity(self):
        info = self.root.stat()
        return digest(f'{self.root}:{info.st_dev}:{info.st_ino}'.encode())

    def capture(self, name):
        target = self.path(name)
        if not target.exists():
            raise FileNotFoundError('Observation target is missing')
        if not target.is_file():
            raise ValueError('Observation requires an existing regular file')
        if not target.stat().st_mode & 0o444:
            raise PermissionError('File is no longer readable')
        content = target.read_bytes()
        reference = {'kind': 'local-file-v1', 'workspace': self.identity(),
                     'path': target.relative_to(self.root).as_posix(),
                     'sha256': digest(content), 'observed_at': datetime.now(UTC).isoformat(),
                     'scope': sorted(self.scope()) if self.scope() is not None else None}
        return content, reference

    def require(self, name, expected):
        if not isinstance(expected, dict) or not expected.get('observed_at'):
            raise ValueError('Expected a structured source observation')
        # Check current authority/binding before reading bytes. A historical reference
        # never restores an earlier scope or grants access to a different path.
        target = self.path(name)
        binding = {'kind': 'local-file-v1', 'workspace': self.identity(),
                   'path': target.relative_to(self.root).as_posix(),
                   'scope': sorted(self.scope()) if self.scope() is not None else None}
        if any(value != expected.get(key) for key, value in binding.items()):
            raise ValueError('Stale revision or different workspace, path or scope binding')
        content, current = self.capture(name)
        if any(current[key] != expected.get(key)
               for key in ('kind', 'workspace', 'path', 'sha256', 'scope')):
            raise ValueError('Stale revision or different workspace, path or scope binding')
        return content

    def check(self, reference):
        if not isinstance(reference, dict) or reference.get('kind') != 'local-file-v1':
            return {'status': 'unverifiable', 'reason': 'Unsupported source revision'}
        try:
            self.require(reference['path'], reference)
        except (OSError, ValueError, KeyError) as exc:
            return {'status': 'stale', 'reason': str(exc)}
        return {'status': 'fresh', 'observation': reference}

    @asynccontextmanager
    async def lock(self):
        # A stable inode, never replaced/unlinked. All local tool writers share this lock.
        fd = os.open(self.root / '.atrm-write.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    await asyncio.sleep(0.01)
            yield
        finally:
            os.close(fd)

    def replace(self, target, content):
        """Synchronous commit boundary: no detached worker can write after cancellation."""
        fd, name = tempfile.mkstemp(prefix='.atrm-write-', dir=target.parent)
        try:
            with os.fdopen(fd, 'wb') as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
            if target.exists():
                # Preserve owner, permission mode and supported extended attributes, but not
                # timestamps: the new content gets a fresh modification time like a normal write.
                # If ownership cannot be preserved (for example an unprivileged writer of a
                # group-writable file owned by another user), fail before commit.
                info = os.stat(target)
                current = os.stat(name)
                if (current.st_uid, current.st_gid) != (info.st_uid, info.st_gid):
                    try:
                        os.chown(name, info.st_uid, info.st_gid)
                    except PermissionError as exc:
                        raise PermissionError(
                            'Cannot preserve file ownership with atomic replacement; file left unchanged') from exc
                os.chmod(name, stat.S_IMODE(info.st_mode))
                copy_xattrs = getattr(shutil, '_copyxattr', None)
                if copy_xattrs is not None and hasattr(os, 'listxattr'):
                    copy_xattrs(str(target), name)
            os.replace(name, target)
        finally:
            if os.path.exists(name):
                os.unlink(name)
