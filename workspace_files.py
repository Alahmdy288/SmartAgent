"""Bounded, local-only workspace file imports/exports for SmartAgent.

Archive contents are DATA, not instructions. Never automatically execute extracted code.
"""
from __future__ import annotations

import io
import os
import re
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from security_paths import checked_path, private_name, reparse, PRIVATE_DIRS

MAX_UPLOAD = 100 * 1024 * 1024
MAX_ARCHIVE_ITEMS = 4000
MAX_ARCHIVE_UNCOMPRESSED = 512 * 1024 * 1024
MAX_SINGLE_UNCOMPRESSED = 256 * 1024 * 1024
MAX_EXPORT_BYTES = 512 * 1024 * 1024
SKIP_DIRS = set(PRIVATE_DIRS)
SKIP_FILES = {'.env', '.env.local', 'credentials.json', 'secrets.json'}


def filename_safe(raw: str) -> str:
    name = str(raw).replace('\\', '/').split('/')[-1].strip()
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).rstrip(' .')
    if not name or name in ('.', '..'):
        raise ValueError('اسم الملف غير صالح.')
    if name.split('.')[0].upper() in {'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(1,10)),*(f'LPT{i}' for i in range(1,10))}:
        name = '_' + name
    return name[:180]


def safe_target(base: Path, rel: str = '') -> Path:
    return checked_path(base, rel)


def unused_path(parent: Path, name: str, folder: bool = False) -> Path:
    name = filename_safe(name)
    candidate = parent / name
    n = 2
    while candidate.exists() or reparse(candidate):
        stem, suffix = (name, '') if folder else (Path(name).stem, Path(name).suffix)
        candidate = parent / f'{stem} ({n}){suffix}'
        n += 1
    return candidate


def files_list(workspace: Path, limit: int = 250) -> dict:
    root = Path(workspace).resolve()
    root.mkdir(parents=True, exist_ok=True)
    data = []
    truncated = False
    for current, dirs, files in os.walk(root, followlinks=False):
        current = Path(current)
        dirs[:] = sorted(d for d in dirs if d.casefold() not in SKIP_DIRS and not d.startswith('.') and not private_name(d) and not reparse(current/d))
        for name, is_dir in [(d, True) for d in dirs] + [(f, False) for f in sorted(files)]:
            if name.startswith('.') or private_name(name) or name.casefold() in SKIP_DIRS: continue
            path = current / name
            if reparse(path) or (path.is_file() and path.stat().st_nlink > 1): continue
            rel = path.relative_to(root).as_posix()
            try:
                size = 0 if is_dir else path.stat().st_size
            except OSError:
                continue
            data.append({'path': rel, 'name':name, 'directory':is_dir, 'size':size})
            if len(data) >= limit:
                truncated = True
                break
        if truncated: break
    return {'workspace':str(root), 'items':data, 'truncated':truncated}


def import_upload(workspace: Path, input_stream, length: int, original_name: str, extract: bool = False) -> dict:
    if not 0 < length <= MAX_UPLOAD:
        raise ValueError('حجم الملف غير صالح. الحد الأقصى 100 ميجابايت.')
    root = Path(workspace).resolve()
    root.mkdir(parents=True, exist_ok=True)
    uploads = safe_target(root, 'uploads')
    uploads.mkdir(exist_ok=True)
    safe_name = filename_safe(original_name)
    destination = unused_path(uploads, safe_name)
    try:
        with destination.open('xb') as target:
            remaining = length
            while remaining > 0:
                chunk = input_stream.read(min(1024 * 1024, remaining))
                if not chunk: raise ValueError('انقطع رفع الملف قبل الاكتمال.')
                target.write(chunk)
                remaining -= len(chunk)
        response = {'name': destination.name,'file_path':destination.relative_to(root).as_posix(),
                    'size':length,'extracted':False}
        if extract:
            if destination.suffix.lower() != '.zip':
                raise ValueError('فك الضغط متاح لملفات ZIP فقط.')
            response.update(extract_zip(root, destination))
            response.update(project_root_hint(root, response['project_path']))
        return response
    except Exception:
        # Invalid zip still remains uploaded for inspection; partial streams don't.
        if destination.is_file() and destination.stat().st_size != length:
            destination.unlink(missing_ok=True)
        raise


def extract_zip(workspace: Path, archive: Path) -> dict:
    root = Path(workspace).resolve()
    project_root = safe_target(root, 'projects')
    project_root.mkdir(exist_ok=True)
    with zipfile.ZipFile(archive, 'r') as zf:
        infos = zf.infolist()
        if not infos or len(infos) > MAX_ARCHIVE_ITEMS:
            raise ValueError('الأرشيف فارغ أو يحتوي عدداً كبيراً من الملفات.')
        total = 0
        normalized = []
        for item in infos:
            raw = item.filename.replace('\\', '/')
            path = PurePosixPath(raw)
            parts = path.parts
            if not parts or raw.startswith('/') or any(p in ('.', '..', '') or ':' in p for p in parts):
                raise ValueError('الأرشيف يحتوي مسارات غير آمنة، وتم إلغاء فك الضغط.')
            if any(p.casefold() in SKIP_DIRS for p in parts):
                continue
            if any(filename_safe(p) != p for p in parts):
                raise ValueError('الأرشيف يحتوي أسماء ملفات غير مدعومة في Windows.')
            unix_mode = (item.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(unix_mode):
                raise ValueError('الأرشيف يحتوي روابط رمزية، وتم رفضه.')
            if item.flag_bits & 0x1:
                raise ValueError('الأرشيف المشفر غير مدعوم.')
            total += item.file_size
            if item.file_size > MAX_SINGLE_UNCOMPRESSED or total > MAX_ARCHIVE_UNCOMPRESSED:
                raise ValueError('حجم الملفات بعد فك الضغط يتجاوز الحدود الآمنة.')
            normalized.append((item,parts))
        folder = filename_safe(archive.stem)
        dest = unused_path(project_root, folder, folder=True)
        staging = Path(tempfile.mkdtemp(prefix='.import_', dir=project_root))
        try:
            for item, parts in normalized:
                target = staging.joinpath(*parts)
                if not target.resolve(strict=False).is_relative_to(staging):
                    raise ValueError('مسار غير آمن داخل ZIP.')
                if item.is_dir():
                    target.mkdir(parents=True,exist_ok=True)
                else:
                    target.parent.mkdir(parents=True,exist_ok=True)
                    with zf.open(item) as source, target.open('xb') as output:
                        shutil.copyfileobj(source,output,1024*1024)
            staging.rename(dest)
        finally:
            if staging.exists(): shutil.rmtree(staging)
    return {'extracted':True,'project_path':dest.relative_to(root).as_posix(),
            'files_in_archive':len(normalized)}


def download_path(workspace: Path, rel: str) -> Path:
    root = Path(workspace).resolve()
    target = safe_target(root, rel)
    if not target.is_file() or reparse(target):
        raise ValueError('الملف غير موجود أو ليس ملفاً عادياً.')
    return target


def zip_export(workspace: Path, rel: str = ''):
    """Return a seekable temporary zip, name, and length. Caller closes it."""
    root = Path(workspace).resolve()
    base = safe_target(root, rel)
    if not base.is_dir() or reparse(base):
        raise ValueError('مجلد المشروع المطلوب غير موجود.')
    temporary = tempfile.SpooledTemporaryFile(max_size=8*1024*1024,mode='w+b')
    count, total = 0, 0
    try:
        with zipfile.ZipFile(temporary,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=5,allowZip64=True) as zf:
            for current, dirs, files in os.walk(base,followlinks=False):
                current=Path(current)
                dirs[:]=[d for d in dirs if d.casefold() not in SKIP_DIRS and not d.startswith('.') and not private_name(d) and not reparse(current/d) and not (base == root and current == root and d == 'exports')]
                for name in files:
                    if private_name(name) or name.startswith('.'): continue
                    path=current/name
                    if reparse(path) or not path.is_file() or path.stat().st_nlink > 1: continue
                    total += path.stat().st_size
                    count += 1
                    if total > MAX_EXPORT_BYTES or count > MAX_ARCHIVE_ITEMS:
                        raise ValueError('المشروع كبير جداً للتصدير. الحد الأقصى 512 ميجابايت أو 4000 ملف.')
                    zf.write(path,arcname=path.relative_to(base).as_posix())
        temporary.seek(0,io.SEEK_END)
        length=temporary.tell()
        temporary.seek(0)
        name=filename_safe((base.name if rel else 'SmartAgent_Project')+'.zip')
        return temporary, name, length
    except Exception:
        temporary.close()
        raise


# v0.8.5: project-aware, bounded browsing. Imported archives are never executed.
PROJECT_MANIFESTS = {'pubspec.yaml': 'Flutter', 'pyproject.toml': 'Python',
                     'requirements.txt': 'Python', 'package.json': 'Node.js',
                     'Cargo.toml': 'Rust', 'pom.xml': 'Java', 'build.gradle': 'Gradle',
                     'composer.json': 'PHP', 'go.mod': 'Go'}


def project_root_hint(workspace: Path, imported: str) -> dict:
    """Recommend a real source root, e.g. archive/PasswordManager_Android with pubspec.yaml.
    Never traverse symlinks or hidden directories. Do not read code or secrets here.
    """
    root = Path(workspace).resolve()
    imported_root = safe_target(root, imported)
    if not imported_root.is_dir():
        raise ValueError('المشروع المستورد غير موجود.')
    matches = []
    for current, dirs, filenames in os.walk(imported_root, followlinks=False):
        current = Path(current)
        depth = len(current.relative_to(imported_root).parts)
        dirs[:] = sorted(d for d in dirs if depth < 4 and d.casefold() not in SKIP_DIRS and not d.startswith('.') and not private_name(d) and not reparse(current/d))
        if reparse(current): continue
        present = [n for n in filenames if n in PROJECT_MANIFESTS]
        if present:
            priority = max(5 if n in ('pubspec.yaml','pyproject.toml','package.json') else 2 for n in present)
            matches.append((-priority, depth, str(current.relative_to(imported_root)).lower(), current, present))
    if matches:
        _, _, _, chosen, manifests = min(matches)
    else:
        chosen, manifests = imported_root, []
    return {'recommended_project_path': chosen.relative_to(root).as_posix(),
            'recommended_project_name': chosen.name,
            'framework': PROJECT_MANIFESTS.get(manifests[0], 'غير محدد') if manifests else 'غير محدد',
            'manifests': manifests}


def list_project_imports(workspace: Path, limit: int = 100) -> dict:
    root = Path(workspace).resolve()
    library = safe_target(root, 'projects')
    items = []
    if library.is_dir():
        for folder in sorted(library.iterdir(), key=lambda f: f.name.lower()):
            if len(items) >= limit: break
            if not folder.is_dir() or reparse(folder) or folder.name.startswith('.'): continue
            hint = project_root_hint(root, folder.relative_to(root).as_posix())
            items.append({'name':folder.name, 'archive_path':folder.relative_to(root).as_posix(), **hint})
    return {'workspace':str(root), 'items':items}


def files_children(workspace: Path, rel: str = '', limit: int = 200) -> dict:
    """Only one directory level. The old flattened list remains for API compatibility."""
    root = Path(workspace).resolve()
    root.mkdir(parents=True, exist_ok=True)
    target = safe_target(root, rel)
    if not target.is_dir() or reparse(target):
        raise ValueError('المجلد المطلوب غير موجود.')
    contents = []
    total=0
    for child in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if child.name.startswith('.') or private_name(child.name) or child.name.casefold() in SKIP_DIRS or reparse(child):
            continue
        total += 1
        if len(contents) >= limit:continue
        try:
            directory=child.is_dir()
            contents.append({'path':child.relative_to(root).as_posix(), 'name':child.name,
                             'directory':directory, 'size':0 if directory else child.stat().st_size})
        except OSError:continue
    return {'workspace':str(root), 'folder':rel, 'items':contents, 'truncated':total>limit, 'total':total}
