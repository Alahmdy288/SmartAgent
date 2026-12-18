"""Explicit one-time model download for optional offline Arabic ASR."""
import argparse
from pathlib import Path

from voice_engine import MODEL_DIR, SUPPORTED


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', choices=sorted(SUPPORTED), default='base')
    args = parser.parse_args()
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        print('faster-whisper is not installed. Run install_offline_voice.bat first.')
        return 2
    MODEL_DIR.mkdir(exist_ok=True, parents=True)
    print('Downloading model once into:', MODEL_DIR, flush=True)
    print('Model:', args.model, flush=True)
    try:
        WhisperModel(args.model, device='cpu', compute_type='int8',
                     download_root=str(MODEL_DIR), cpu_threads=4)
    except Exception as exc:
        print('DOWNLOAD ERROR:', exc, flush=True)
        return 1
    print('READY. Voice recordings will be transcribed locally after this download.', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
