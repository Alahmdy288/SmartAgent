"""Portable non-blocking per-installation process lock (app and updater)."""
import os
from pathlib import Path

class LockBusyError(RuntimeError):
    pass

class InstanceLock:
    def __init__(self, path):
        self.path = Path(path)
        self.stream = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.is_symlink():
            raise LockBusyError('مسار قفل التطبيق ليس آمناً.')
        stream = self.path.open('a+b')
        try:
            stream.seek(0, 2)
            if not stream.tell():
                stream.write(b'\0')
                stream.flush()
            stream.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            stream.close()
            raise LockBusyError('SmartAgent قيد التشغيل أو التحديث. أغلق النسخة الحالية أولاً.') from exc
        self.stream = stream
        return self

    def __exit__(self, *_):
        if self.stream is not None:
            self.stream.close()  # OS releases advisory lock; never unlink lock path.
            self.stream = None
