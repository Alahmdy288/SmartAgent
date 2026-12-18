import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from voice_engine import SpeechTranscriber, MAX_AUDIO
from web_ui import AgentSession, start_server


class Segment:
    def __init__(self, text):
        self.text=text


class WhisperStub:
    calls=[]
    def __init__(self, name, **kwargs):
        WhisperStub.calls.append((name,kwargs))
    def transcribe(self, filename, **kwargs):
        assert Path(filename).exists()
        assert kwargs['language']=='ar'
        return [Segment('أنشئ'),Segment('برنامج ديون')],None


class FakeAgent:
    def __init__(self, workspace, model, endpoint, notify, approve, stop_event, max_steps):
        self.notify=notify
        self.last_outcome='partial'
    def execute_task(self, text):
        self.notify('answer','أنشأت ملفاً، لكن بقيت اختبارات')


class VoiceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.session=AgentSession(self.root/'config.json',agent_factory=FakeAgent)
        self.session.transcriber=SpeechTranscriber(self.root/'voice_models', factory=WhisperStub)
        self.server=start_server(self.session,0)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.server_close)
        self.port=self.server.server_address[1]

    def http(self, path, data=b'', method='POST', mimetype='audio/webm', token=True, headers=None):
        conn=http.client.HTTPConnection('127.0.0.1',self.port,timeout=5)
        hdr={'Content-Type':mimetype,'X-Voice-Model':'base'}
        if token:hdr['X-SmartAgent-Token']=self.session.token
        if headers:hdr.update(headers)
        conn.request(method,path,body=data,headers=hdr)
        response=conn.getresponse()
        status=response.status
        result=json.loads(response.read())
        conn.close()
        return status,result

    def test_local_voice_text_and_cleanup(self):
        result,data=self.http('/api/transcribe',b'0'*800)
        self.assertEqual(result,200)
        self.assertEqual(data['text'],'أنشئ برنامج ديون')
        self.assertEqual(data['engine'],'local')
        self.assertEqual(list(self.root.glob('*.webm')),[])
        self.assertEqual(len(WhisperStub.calls[-1][1]),6)

    def test_transcript_not_recorded_as_chat_before_user_sends(self):
        chat=self.session.default_chat_id
        self.http('/api/transcribe',b'0'*800)
        self.assertFalse(any(e['type']=='user' for e in self.session.get_state(chat_id=chat)['events']))

    def test_voice_endpoint_auth_and_payload(self):
        status,_=self.http('/api/transcribe',b'0'*800,token=False)
        self.assertEqual(status,403)
        status,_=self.http('/api/transcribe',b'0'*800,mimetype='application/json')
        self.assertEqual(status,415)
        status,_=self.http('/api/transcribe',b'abc')
        self.assertEqual(status,400)
        status,_=self.http('/api/transcribe',b'0'*800,headers={'X-Voice-Model':'very-big'})
        self.assertEqual(status,400)
        status,_=self.http('/api/transcribe',b'0'*800,headers={'Origin':'https://example.org'})
        self.assertEqual(status,403)

    def test_outcome_event_reports_partial_not_false_success(self):
        chat=self.session.default_chat_id
        self.session.start_task({'chat_id':chat,'message':'أنشئ برنامج',
            'ollama_url':'http://127.0.0.1:11434','model':'qwen3.5:9b-q4_K_M',
            'workspace':str(self.root/'project')})
        self.session.worker.join(timeout=5)
        events=self.session.get_state(chat_id=chat)['events']
        outcomes=[e for e in events if e['type']=='task_end']
        self.assertEqual(len(outcomes),1)
        self.assertEqual(outcomes[0]['outcome'],'partial')
        self.assertIn('تبقت',outcomes[0]['text'])

    def test_bad_ollama_health_is_diagnostic(self):
        status,data=self.http('/api/health',b'',method='GET')
        self.assertEqual(status,200)
        self.assertIn('ok',data)


if __name__=='__main__': unittest.main()

class VoiceCommandRoutingTests(unittest.TestCase):
    def test_colloquial_arabic_create(self):
        from agent_core import action_intent, requires_write
        self.assertTrue(action_intent('سوي لي برنامج حسابات'))
        self.assertTrue(requires_write('سوي لي برنامج حسابات'))
    def test_open_windows_application_uses_desktop_tools(self):
        from agent_core import select_tools
        names=[v['function']['name'] for v in select_tools('افتح وورد')]
        self.assertIn('desktop_hotkey', names)
        self.assertIn('desktop_type', names)
    def test_web_command_uses_browser_tools(self):
        from agent_core import select_tools
        names=[v['function']['name'] for v in select_tools('افتح جوجل')]
        self.assertIn('browser_open', names)
