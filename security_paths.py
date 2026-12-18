"""Local workspace policy. Links and Windows reparse points are rejected.
This is not an operating-system sandbox against concurrent hostile processes.
"""
from __future__ import annotations
import os
import stat
from pathlib import Path, PurePosixPath

PRIVATE_NAMES = {'credentials.json', 'secrets.json', 'id_rsa', 'id_ed25519',
                 'id_dsa', 'id_ecdsa', 'service-account.json', 'serviceaccount.json',
                 'keystore', '.npmrc', '.pypirc', '.netrc', '.git-credentials'}
PRIVATE_SUFFIXES = {'.pem', '.pfx', '.p12', '.key', '.keystore', '.jks'}
PRIVATE_DIRS = {'.agent', '.git', '.ssh', '.aws', '.gnupg', '.smartagent_update_backups',
                '.venv', 'node_modules', '__pycache__'}

def private_name(name: str) -> bool:
    n = name.casefold()
    return (n in PRIVATE_NAMES or n == '.env' or n.startswith('.env.') or
            Path(n).suffix in PRIVATE_SUFFIXES)

def reparse(path: Path) -> bool:
    try:
        s = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(s.st_mode) or bool(getattr(s, 'st_file_attributes',0) &
                                            getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT',1024))

def checked_path(base: Path, rel: str='', *, private: bool=False) -> Path:
    base=Path(base).resolve(strict=True)
    if not base.is_dir(): raise ValueError('مساحة العمل غير موجودة.')
    raw = str(rel).replace('\\','/')
    parts = PurePosixPath(raw).parts
    if raw.startswith('/') or '\x00' in raw or any(p=='..' or ':' in p for p in parts):
        raise ValueError('المسار المطلوب غير مسموح.')
    cursor=base
    for p in parts:
        if p.endswith((' ','.')) or not p or (not private and (private_name(p) or p.casefold() in PRIVATE_DIRS)):
            raise ValueError('مسار حساس أو غير مسموح.')
        if os.name=='nt' and Path(p).is_reserved():
            raise ValueError('اسم محجوز في Windows.')
        cursor=cursor/p
        if reparse(cursor): raise ValueError('الروابط ونقاط إعادة التوجيه غير مدعومة.')
    if not cursor.resolve().is_relative_to(base):
        raise ValueError('لا يمكن الوصول إلى ملفات خارج مساحة العمل.')
    if cursor.is_file() and cursor.stat().st_nlink > 1:
        raise ValueError('الملفات ذات الروابط الصلبة غير مدعومة.')
    return cursor
