import tempfile
import threading
import unittest
from pathlib import Path
from voice_setup import model_is_cached, model_candidates, WhisperSetup, compatible_package_versions
from voice_engine import SpeechTranscriber


class VoiceV100(unittest.TestCase):
    def make_candidate(self, root, model, revision, valid=True):
        p = root / ('models--Systran--faster-whisper-' + model) / 'snapshots' / revision
        p.mkdir(parents=True)
        with (p/'model.bin').open('wb') as f:
            f.truncate(1000001 if valid else 20)
        (p/'config.json').write_text('{}')
        return p

    def test_exact_identity_and_multiple_candidates(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.make_candidate(root, 'base.en', '1')
            self.assertFalse(model_is_cached(root,'base'))
            self.make_candidate(root, 'base', 'a', False)
            valid = self.make_candidate(root,'base','b')
            self.assertEqual(model_candidates(root,'base'), [valid])

    def test_prerelease_av_rejected(self):
        self.assertFalse(compatible_package_versions('1.2.1','19.1.0rc1'))
        self.assertFalse(compatible_package_versions('1.2.1','nonsense'))

    def test_candidate_does_not_prove_loadability(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            self.make_candidate(root,'base','a')
            setup=WhisperSetup(root,package_check=lambda:True,validate_model=lambda *_:False)
            self.assertEqual(setup.status()['model_validation']['base'],'candidate_unverified')
            setup.start('base')
            setup.thread.join(3)
            self.assertEqual(setup.status()['stage'],'failed')
            self.assertFalse(setup.busy)

    def test_language_choice(self):
        observed=[]
        class Fake:
            def __init__(self,*a,**kw): pass
            def transcribe(self,*a,**kw):
                observed.append(kw['language'])
                return [],None
        with tempfile.TemporaryDirectory() as td:
            tr=SpeechTranscriber(Path(td),factory=Fake)
            tr.transcribe(b'0'*1000,'audio/webm','base','en')
            tr.transcribe(b'0'*1000,'audio/webm','base','auto')
            self.assertEqual(observed,['en',None])
            with self.assertRaises(ValueError):
                tr.transcribe(b'0'*1000,'audio/webm','base','other')

if __name__ == '__main__': unittest.main()
