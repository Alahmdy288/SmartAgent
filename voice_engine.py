"""Optional local Arabic ASR via faster-whisper (CPU int8).

The application does not download models while handling a voice recording.
Run prepare_offline_voice.py once online to cache a chosen model; afterwards
transcription is local and audio bytes are removed immediately after use.
"""
from __future__ import annotations

import gc
import os
import tempfile
import threading
from pathlib import Path

from paths import APP_DATA
ROOT = Path(__file__).resolve().parent
MODEL_DIR = APP_DATA / 'voice_models'
SUPPORTED = {'tiny', 'base', 'small', 'medium', 'large-v3'}
SUPPORTED_AUDIO = {
    'audio/webm': '.webm',
    'audio/ogg': '.ogg',
    'audio/mp4': '.m4a',
    'audio/wav': '.wav',
}
MAX_AUDIO = 8 * 1024 * 1024


class SpeechTranscriber:
    def __init__(self, model_dir: Path = MODEL_DIR, factory=None):
        self.model_dir = Path(model_dir)
        self._factory = factory
        self.lock = threading.RLock()
        self._models = {}

    def _load(self, name: str):
        if name not in SUPPORTED:
            raise ValueError('نموذج Whisper غير مدعوم. اختر tiny أو base أو small أو medium أو large-v3.')
        if name in self._models:
            return self._models[name]
        # Keep one ASR model in RAM. Files remain cached on disk when switching.
        if self._models:
            self._models.clear()
            gc.collect()
        try:
            factory = self._factory
            if factory is None:
                from faster_whisper import WhisperModel
                factory = WhisperModel
            load_name = name
            if self._factory is None:
                from voice_setup import model_candidates
                candidates = model_candidates(self.model_dir, name)
                if candidates:
                    # Prefer the newest valid candidate; retry incomplete snapshots below.
                    for candidate in reversed(candidates):
                        try:
                            model = factory(str(candidate), device='cpu', compute_type='int8',
                                            download_root=str(self.model_dir), local_files_only=True,
                                            cpu_threads=4, num_workers=1)
                            self._models[name] = model
                            return model
                        except Exception:
                            continue
            model = factory(load_name, device='cpu', compute_type='int8',
                            download_root=str(self.model_dir),
                            local_files_only=True, cpu_threads=4, num_workers=1)
        except ImportError as exc:
            raise RuntimeError('التعرف المحلي غير مثبت. شغّل install_offline_voice.bat أولاً.') from exc
        except Exception as exc:
            raise RuntimeError('نموذج التعرف المحلي غير متاح بعد. شغّل prepare_offline_voice.bat لتنزيله مرة واحدة. ' + str(exc)[:180]) from exc
        self._models[name] = model
        return model

    def transcribe(self, audio: bytes, mime: str, name: str = 'base', language: str = 'ar') -> dict:
        if language not in ('ar', 'en', 'auto'):
            raise ValueError('لغة التعرف غير مدعومة.')
        if mime not in SUPPORTED_AUDIO:
            raise ValueError('صيغة التسجيل غير مدعومة.')
        if not isinstance(audio, bytes) or not 500 < len(audio) <= MAX_AUDIO:
            raise ValueError('التسجيل الصوتي فارغ أو أكبر من 8 ميجابايت.')
        with self.lock:
            model = self._load(name)
            handle, temp_path = tempfile.mkstemp(suffix=SUPPORTED_AUDIO[mime])
            try:
                with os.fdopen(handle, 'wb') as stream:
                    stream.write(audio)
                segments, info = model.transcribe(temp_path, language=None if language == 'auto' else language, beam_size=4,
                                               vad_filter=True,
                                               condition_on_previous_text=False,
                                               initial_prompt='هذه أوامر عربية للتحكم بالكمبيوتر وكتابة البرامج والبحث.' if language == 'ar' else None)
                result = ' '.join(segment.text.strip() for segment in segments).strip()
                return {'text': result, 'engine': 'local', 'model': name, 'language': getattr(info, 'language', language), 'language_probability': getattr(info, 'language_probability', None)}
            except TypeError as exc:
                if 'metadata_errors' in str(exc):
                    raise RuntimeError(
                        'تعارض مكتبات Whisper وPyAV منع تحليل الصوت. أغلق البرنامج وشغّل repair_whisper.bat، ثم أعد المحاولة. ' 
                        'لن تحتاج إلى إعادة تنزيل نموذج Whisper.'
                    ) from exc
                raise
            finally:
                Path(temp_path).unlink(missing_ok=True)
