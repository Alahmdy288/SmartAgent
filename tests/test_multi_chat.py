import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from chat_store import ChatStore
from web_ui import AgentSession

class FakeAgent:
    observed = []
    def __init__(self, workspace, model, endpoint, notify, approve, stop_event, max_steps):
        self.notify = notify
        self.prior_messages = []
    def execute_task(self, prompt):
        FakeAgent.observed.append((prompt, list(self.prior_messages)))
        self.notify('answer', 'الإجابة عن: '+prompt)

class MultiChatTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.config=self.root/'config.json'
        FakeAgent.observed=[]
        self.session=AgentSession(self.config,agent_factory=FakeAgent)
    def run_message(self,chat_id,message):
        response=self.session.start_task({'chat_id':chat_id,'message':message,
            'ollama_url':'http://127.0.0.1:11434','model':'qwen3.5:9b-q4_K_M',
            'workspace':str(self.root/'project'),'max_steps':10})
        self.assertTrue(response['accepted'])
        self.session.worker.join(5)
        self.assertFalse(self.session.busy)

    def test_create_and_switch_isolate_history(self):
        first=self.session.default_chat_id
        second=self.session.create_chat()['id']
        self.run_message(first,'الأول: مراجعة الحسابات')
        self.run_message(second,'الثاني: متابعة المخزون')
        first_state=self.session.get_state(chat_id=first)
        second_state=self.session.get_state(chat_id=second)
        self.assertTrue(any(e['type']=='user' and 'الحسابات' in e['text'] for e in first_state['events']))
        self.assertFalse(any('المخزون' in e['text'] for e in first_state['events']))
        self.assertFalse(any('الحسابات' in e['text'] for e in second_state['events']))
        self.assertNotEqual(first_state['chat_id'],second_state['chat_id'])
        self.assertEqual(len(first_state['chats']),2)
        self.run_message(first,'أكمل من حيث توقفت')
        self.assertTrue(any('مراجعة الحسابات' in x['content'] for x in FakeAgent.observed[-1][1]))
        self.assertFalse(any('المخزون' in x['content'] for x in FakeAgent.observed[-1][1]))

    def test_reload_persists_chats(self):
        chat=self.session.create_chat()['id']
        self.run_message(chat,'اصنع ملفاً جديداً')
        new_session=AgentSession(self.config, agent_factory=FakeAgent)
        state=new_session.get_state(chat_id=chat)
        self.assertTrue(any('ملفاً' in event['text'] for event in state['events']))
        self.assertEqual(new_session.store.previous_dialogue(chat)[0]['role'],'user')
        self.assertEqual(new_session.store.get_chat(chat)['workspace'],str(self.root/'project'))

    def test_rename_and_delete(self):
        chat=self.session.create_chat()['id']
        self.session.rename_chat(chat,'مشروع الديون')
        self.assertEqual(self.session.store.get_chat(chat)['title'],'مشروع الديون')
        with self.assertRaises(ValueError):self.session.rename_chat(chat,' ')
        self.session.delete_chat(chat)
        self.assertIsNone(self.session.store.get_chat(chat))
        with self.assertRaises(ValueError):self.session.get_state(chat_id=chat)
        self.assertGreaterEqual(len(self.session.store.list_chats()),1)

    def test_approval_and_busy_conversation_guard(self):
        class PendingAgent:
            def __init__(self, workspace, model, endpoint, notify, approve, stop_event, max_steps):
                self.approve=approve
            def execute_task(self,prompt):
                self.approve('write_file','text')
        self.session.agent_factory=PendingAgent
        chat1=self.session.default_chat_id
        chat2=self.session.create_chat()['id']
        self.session.start_task({'chat_id':chat1,'message':'إنشاء ملف','ollama_url':'http://127.0.0.1:11434',
            'model':'m','workspace':str(self.root/'project')})
        for _ in range(100):
            waiting=self.session.get_state(chat_id=chat1)['pending_approval_ids']
            if waiting:break
            time.sleep(.01)
        self.assertTrue(waiting)
        self.assertEqual(self.session.get_state(chat_id=chat2)['pending_approval_ids'],[])
        with self.assertRaises(RuntimeError):self.session.delete_chat(chat1)
        with self.assertRaises(ValueError):self.session.answer_approval(waiting[0], True, chat_id=chat2)
        self.session.answer_approval(waiting[0],False,chat_id=chat1)
        self.session.worker.join(5)
        self.session.delete_chat(chat1)

    def test_empty_store_recreated_and_latest_index(self):
        a=self.session.default_chat_id
        self.session.delete_chat(a)
        b=self.session.default_chat_id
        self.assertNotEqual(a,b)
        self.assertEqual(len(self.session.get_state()['chats']),1)
        self.assertEqual(self.session.store.latest_id(b),0)

if __name__=='__main__':unittest.main()
