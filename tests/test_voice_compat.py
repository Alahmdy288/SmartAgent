"""Regression checks for faster-whisper and PyAV 19 incompatibility."""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from voice_engine import SpeechTranscriber
from voice_setup import WhisperSetup, compatible_package_versions
from web_ui import AgentSession, start_server


class BrokenWhisper:
    def __init__(self, *args, **kwargs):
        pass
    def transcribe(self, path, **kwargs):
        raise TypeError("open() got an unexpected keyword argument 'metadata_errors'")


class CompatibilityTests(unittest.TestCase):
    def test_known_bad_combination(self):
        self.assertFalse(compatible_package_versions('1.2.1', '19.0.1'))
        self.assertFalse(compatible_package_versions('1.2.0', '19.0.0'))
        self.assertTrue(compatible_package_versions('1.2.1', '18.1.0'))
        self.assertTrue(compatible_package_versions('1.3.0', '19.0.1'))

    def test_incompatible_package_can_be_repaired_without_model_download(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            state={'compatible':False,'install_calls':0,'download_calls':0}
            model=root/'models--Systran--faster-whisper-base'/'snapshots'/'dummy'
            model.mkdir(parents=True)
            with (model/'model.bin').open('wb') as f:f.truncate(1000001)
            (model/'config.json').write_text('{}')
            def install():
                state['install_calls']+=1
                state['compatible']=True
            def download(*args):state['download_calls']+=1
            setup=WhisperSetup(root, package_check=lambda:True,
                compatibility_check=lambda:state['compatible'],
                install_package=install,download_model=download)
            self.assertFalse(setup.status()['compatible'])
            setup.start('base')
            setup.thread.join(3)
            self.assertTrue(setup.status()['compatible'])
            self.assertEqual(setup.status()['stage'],'ready')
            self.assertEqual(state['install_calls'],1)
            self.assertEqual(state['download_calls'],0)

    def test_transcriber_reports_remedy_and_cleans_temp(self):
        with tempfile.TemporaryDirectory() as d:
            transcriber=SpeechTranscriber(Path(d),factory=BrokenWhisper)
            with self.assertRaisesRegex(RuntimeError,'repair_whisper.bat'):
                transcriber.transcribe(b'0'*1000,'audio/webm')

    def test_http_returns_json_error_not_disconnect(self):
        with tempfile.TemporaryDirectory() as d:
            session=AgentSession(Path(d)/'config.json')
            session.transcriber=SpeechTranscriber(Path(d)/'models',factory=BrokenWhisper)
            server=start_server(session,0)
            thread=threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                conn=http.client.HTTPConnection('127.0.0.1',server.server_address[1],timeout=5)
                conn.request('POST','/api/transcribe', b'0'*1000,
                             headers={'Content-Type':'audio/webm','X-Voice-Model':'base','X-SmartAgent-Token':session.token})
                res=conn.getresponse()
                self.assertEqual(res.status,400)
                data=json.loads(res.read())
                self.assertIn('repair_whisper.bat',data['error'])
                conn.close()
            finally:
                server.shutdown()
                server.server_close()

if __name__=='__main__':unittest.main()
