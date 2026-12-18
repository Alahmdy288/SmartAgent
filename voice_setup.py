"""User-initiated optional Whisper installation and model download.

The installer never downloads anything on startup or on voice-recording requests.
Only an authenticated local POST may start this operation. Models are cached
under the application's voice_models directory, separately from Ollama.
"""
from __future__ import annotations

import importlib.util
from importlib import metadata
import subprocess
import sys
import threading
import json
import re
import time
from pathlib import Path

from voice_engine import SUPPORTED


def has_whisper() -> bool:
    try:
        return importlib.util.find_spec('faster_whisper') is not None
    except (ValueError, ImportError, AttributeError):
        return False


def compatible_package_versions(whisper_version: str, av_version: str) -> bool:
    """Known incompatibility: faster-whisper <=1.2.1 with PyAV 19+.

    Newer faster-whisper releases may support the newer PyAV API.
    """
    try:
        from packaging.version import Version, InvalidVersion
        fw, av = Version(whisper_version), Version(av_version)
        return not (fw.release[:3] <= (1, 2, 1) and av.major >= 19)
    except ImportError:
        # Conservative fallback when packaging has not been installed yet.
        def version(value):
            match = re.match(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", value)
            return tuple(int(x or 0) for x in match.groups()) if match else None
        fw, av = version(whisper_version), version(av_version)
        return bool(fw and av and not (fw <= (1,2,1) and av[0] >= 19))
    except (ValueError, TypeError):
        return False


def voice_dependencies_compatible() -> bool:
    """Check the known installed PyAV/faster-whisper version conflict without loading models."""
    try:
        whisper_version = metadata.version('faster-whisper')
        av_version = metadata.version('av')
        return compatible_package_versions(whisper_version, av_version)
    except (metadata.PackageNotFoundError, ValueError):
        return False


def model_candidates(folder: Path, model: str):
    """Return exact model candidates, not a claim of model integrity."""
    folder = Path(folder)
    if model not in SUPPORTED or not folder.is_dir():
        return []
    repo = folder / f'models--Systran--faster-whisper-{model}'
    # Windows is case-insensitive; exact model identity rather than substring.
    snapshots = repo / 'snapshots'
    candidates = [folder / model]
    try:
        candidates.extend(sorted(snapshots.iterdir()))
    except OSError:
        pass
    result = []
    for candidate in candidates:
        try:
            binary = candidate / 'model.bin'
            config = candidate / 'config.json'
            if not binary.is_file() or binary.stat().st_size <= 1_000_000:
                continue
            if not config.is_file() or config.stat().st_size > 1_000_000:
                continue
            if not isinstance(json.loads(config.read_text(encoding='utf-8')), dict):
                continue
            result.append(candidate)
        except (OSError, ValueError, UnicodeError):
            continue
    return result


def candidate_signature(folder: Path, model: str):
    signature=[]
    for candidate in model_candidates(folder, model):
        try:
            files=[]
            for filename in ('model.bin', 'config.json', 'tokenizer.json', 'vocabulary.json'):
                path=candidate/filename
                if path.is_file():
                    info=path.stat()
                    files.append((filename, info.st_size, info.st_mtime_ns))
            signature.append((str(candidate), tuple(files)))
        except OSError:
            continue
    return tuple(signature)


def model_is_cached(folder: Path, model: str) -> bool:
    """Candidate presence only; true loadability is checked independently."""
    return bool(model_candidates(folder, model))


class WhisperSetup:
    def __init__(self, models_path: Path, *, package_check=has_whisper,
                 install_package=None, download_model=None, compatibility_check=None, maintenance_lock=None, validate_model=None):
        self.models_path = Path(models_path)
        self.package_check = package_check
        self.compatibility_check = (compatibility_check if compatibility_check is not None else
                                    (voice_dependencies_compatible if package_check is has_whisper else lambda: True))
        self._install_package = install_package or self._default_install_package
        self._download_model = download_model or self._default_download_model
        self.lock = threading.Lock()
        self.maintenance_lock = maintenance_lock or threading.RLock()
        self._validate_model = validate_model or (self._default_validate_model if download_model is None and package_check is has_whisper else None)
        self._inventory_cache = None
        self._inventory_at = 0.0
        self._verified = {}
        self._signatures = {}
        self.busy = False
        self.stage = 'idle'
        self.message = 'يمكن تثبيت Whisper محلياً عند الحاجة.'
        self.requested_model = None
        self.error = None
        self.thread = None

    @staticmethod
    def _default_install_package():
        if getattr(sys, 'frozen', False):
            raise RuntimeError('تثبيت مكتبات الصوت من نسخة EXE غير متاح؛ استخدم نسخة Python أو حزمة صوت مجهزة.')
        if any(name in sys.modules for name in ('av', 'faster_whisper', 'ctranslate2')):
            raise RuntimeError('أغلق SmartAgent وشغّل repair_whisper.bat ثم أعد التشغيل لتجنب خلط المكتبات المحملة.')
        result = subprocess.run(
            [sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check',
             'faster-whisper>=1.1,<2', 'av==18.1.0'],
            capture_output=True, text=True, errors='replace', timeout=900,
            stdin=subprocess.DEVNULL, shell=False,
        )
        if result.returncode:
            message = (result.stderr or result.stdout).strip()[-650:]
            raise RuntimeError('فشل تثبيت مكتبة faster-whisper: ' + message)

    @staticmethod
    def _default_download_model(model: str, folder: Path):
        if getattr(sys, 'frozen', False):
            raise RuntimeError('جهّز نموذج الصوت عبر نسخة Python وانقله إلى مجلد النماذج قبل استخدام EXE.')
        folder.mkdir(parents=True, exist_ok=True)
        code = "from faster_whisper.utils import download_model; import sys; download_model(sys.argv[1],cache_dir=sys.argv[2],local_files_only=False)"
        subprocess.run([sys.executable, '-c', code, model, str(folder)], check=True,
                       capture_output=True, timeout=3600, stdin=subprocess.DEVNULL)

    @staticmethod
    def _default_validate_model(model: str, folder: Path):
        if getattr(sys, 'frozen', False):
            raise RuntimeError('تحقق من تحميل النموذج بواسطة وظيفة التفريغ المحلي في نسخة EXE.')
        code = "from faster_whisper import WhisperModel; import sys; WhisperModel(sys.argv[1],device='cpu',compute_type='int8',local_files_only=True,download_root=sys.argv[2],cpu_threads=1)"
        for candidate in model_candidates(folder, model):
            result = subprocess.run([sys.executable, '-c', code, str(candidate), str(folder)],
                                    capture_output=True, timeout=180, stdin=subprocess.DEVNULL)
            if result.returncode == 0:
                return True
        return False

    def status(self):
        with self.lock:
            installed = bool(self.package_check())
            compatible = bool(self.compatibility_check()) if installed else False
            warning = ('مكتبة PyAV غير متوافقة مع faster-whisper. اضغط «إصلاح توافق Whisper» دون إعادة تنزيل النموذج.'
                       if installed and not compatible else '')
            now = time.monotonic()
            if self._inventory_cache is None or now - self._inventory_at >= 5:
                self._signatures = {name: candidate_signature(self.models_path, name) for name in sorted(SUPPORTED)}
                self._inventory_cache = {name:bool(signature) for name,signature in self._signatures.items()}
                self._inventory_at = now
            status = {'installed': installed, 'compatible': compatible, 'compatibility_warning': warning,
                      'models': dict(self._inventory_cache),
                      'model_validation': {name: 'load_verified' if self._signatures[name] and self._verified.get(name)==self._signatures[name] else
                                           ('candidate_unverified' if present else 'missing')
                                           for name, present in self._inventory_cache.items()},
                      'busy': self.busy, 'stage': self.stage,
                      'message': self.message, 'requested_model': self.requested_model,
                      'error': self.error}
            return status

    def start(self, model: str):
        if model not in SUPPORTED:
            raise ValueError('نموذج Whisper غير مدعوم. اختر tiny أو base أو small أو medium أو large-v3.')
        with self.lock:
            if self.busy:
                raise RuntimeError('جارٍ تثبيت أو تنزيل Whisper بالفعل.')
            self.busy = True
            self.stage = 'starting'
            self.message = 'بدء التثبيت والتنزيل بناءً على طلبك…'
            self.error = None
            self.requested_model = model
            self.thread = threading.Thread(target=self._run, args=(model,), daemon=True,
                                           name='SmartAgent-Whisper-install')
            try:
                self.thread.start()
            except BaseException:
                self.busy = False
                raise
        return {'accepted': True, 'message': f'بدأ تجهيز نموذج Whisper {model}.'}

    def _set(self, stage: str, message: str, error=None):
        with self.lock:
            self.stage = stage
            self.message = message
            self.error = error

    def _run(self, model: str):
        try:
            with self.maintenance_lock:
                self._run_locked(model)
        except Exception as exc:
            self._set('failed', 'فشل تجهيز Whisper. ' + str(exc)[:600], str(exc)[:600])
        finally:
            with self.lock:
                self._inventory_cache = None
                self.busy = False

    def _run_locked(self, model: str):
        try:
            if not self.package_check() or not self.compatibility_check():
                self._set('installing', 'جارٍ تثبيت مكتبة faster-whisper. يتطلب ذلك الإنترنت…')
                self._install_package()
                # Some Python versions cache previous import discovery.
                importlib.invalidate_caches()
            if not self.package_check():
                raise RuntimeError('لم تظهر مكتبة faster-whisper بعد التثبيت؛ راجع سجل تثبيت pip.')
            if not self.compatibility_check():
                raise RuntimeError('تعارض نسخ Whisper وPyAV ما زال قائماً. شغّل repair_whisper.bat بعد إغلاق البرنامج.')
            if not model_is_cached(self.models_path, model):
                self._set('downloading', f'جارٍ تنزيل نموذج Whisper {model}… قد يستغرق ذلك حسب الاتصال.')
                self._download_model(model, self.models_path)
            if not model_is_cached(self.models_path, model):
                raise RuntimeError('لم أجد ملف model.bin بعد تنزيل نموذج Whisper.')
            if self._validate_model:
                self._set('validating', 'جارٍ فحص تحميل النموذج محليًا دون اتصال…')
                before = candidate_signature(self.models_path, model)
                if not self._validate_model(model, self.models_path):
                    raise RuntimeError('ملفات النموذج موجودة لكن فشل تحميلها محليًا؛ تحقق من اكتمال التنزيل.')
                after = candidate_signature(self.models_path, model)
                if not before or before != after:
                    raise RuntimeError('تغيرت ملفات النموذج أثناء التحقق، أعد الفحص.')
                with self.lock:
                    self._verified[model] = after
            self._set('ready', f'Whisper {model} جاهز للتعرف المحلي على صوتك.')
        except Exception:
            raise
