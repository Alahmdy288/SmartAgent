"""Switching Whisper and reply voices without re-downloading existing models."""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from voice_engine import SpeechTranscriber, SUPPORTED
from voice_setup import WhisperSetup, model_is_cached
from web_ui import AgentSession, start_server


class FakeSegment:
    text = 'هذا اختبار ناجح'

class FakeWhisper:
    created = []
    def __init__(self, name, **options):
        self.name = name
        self.created.append(name)
    def transcribe(self, path, **options):
        return [FakeSegment()], None


def cache_model(path, model):
    folder = path / f'models--Systran--faster-whisper-{model}' / 'snapshots' / 'test'
    folder.mkdir(parents=True)
    with (folder/'model.bin').open('wb') as fp:
        fp.truncate(1_000_001)
    (folder/'config.json').write_text('{}', encoding='utf8')


class VoiceModelsTest(unittest.TestCase):
    def test_all_multilingual_models_supported(self):
        self.assertEqual(SUPPORTED, {'tiny','base','small','medium','large-v3'})

    def test_switches_in_memory_not_disk(self):
        with tempfile.TemporaryDirectory() as td:
            tr = SpeechTranscriber(Path(td), factory=FakeWhisper)
            self.assertEqual(tr.transcribe(b'0'*900,'audio/webm','base')['model'], 'base')
            self.assertEqual(list(tr._models),['base'])
            self.assertEqual(tr.transcribe(b'0'*900,'audio/webm','small')['model'], 'small')
            self.assertEqual(list(tr._models),['small'])
            self.assertEqual(tr.transcribe(b'0'*900,'audio/webm','base')['model'], 'base')
            self.assertEqual(list(tr._models),['base'])

    def test_large_model_cache_and_user_requested_download_only(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            downloads=[]
            def download(model, folder):
                downloads.append(model)
                cache_model(folder, model)
            setup=WhisperSetup(root, package_check=lambda:True, download_model=download)
            self.assertEqual(downloads,[])
            self.assertFalse(setup.status()['models']['large-v3'])
            setup.start('large-v3')
            setup.thread.join(3)
            self.assertTrue(setup.status()['models']['large-v3'])
            self.assertEqual(downloads,['large-v3'])
            setup.start('large-v3')
            setup.thread.join(3)
            self.assertEqual(downloads,['large-v3'])
            setup.start('tiny')
            setup.thread.join(3)
            self.assertEqual(downloads,['large-v3','tiny'])
            self.assertTrue(model_is_cached(root, 'large-v3'))

    def test_server_lists_multiple_models_and_rejects_unsupported(self):
        with tempfile.TemporaryDirectory() as td:
            session=AgentSession(Path(td)/'config.json')
            server=start_server(session,0)
            worker=threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                conn=http.client.HTTPConnection('127.0.0.1',server.server_address[1],timeout=5)
                conn.request('GET','/api/voice/status',headers={'X-SmartAgent-Token':session.token})
                response=conn.getresponse()
                self.assertEqual(response.status,200)
                self.assertEqual(set(json.loads(response.read())['models']),SUPPORTED)
                conn.close()
                conn=http.client.HTTPConnection('127.0.0.1',server.server_address[1],timeout=5)
                conn.request('POST','/api/voice/install',body=json.dumps({'model':'../../etc'}),headers={
                    'X-SmartAgent-Token':session.token,'Content-Type':'application/json'})
                response=conn.getresponse()
                self.assertEqual(response.status,400)
                conn.close()
            finally:
                server.shutdown()
                server.server_close()

    def test_web_controls_exist_and_model_preferences_persist(self):
        root=Path(__file__).resolve().parents[1]
        html=(root/'webui/index.html').read_text(encoding='utf8')
        js=(root/'webui/app.js').read_text(encoding='utf8')
        for model in sorted(SUPPORTED):
            self.assertIn(f'value="{model}"',html)
        self.assertIn('id="ttsVoice"',html)
        self.assertIn('id="testVoiceBtn"',html)
        self.assertIn("'localModel','ttsVoice'",js)
        self.assertIn('localStorage.setItem',js)
        self.assertIn("'X-Voice-Model':model",js)


if __name__=='__main__':unittest.main()
