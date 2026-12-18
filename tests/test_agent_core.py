import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from agent_core import LocalAgent, select_tools, action_intent, requires_write


class AgentLoopTests(unittest.TestCase):
    def build(self, folder, approve=True, max_steps=7):
        msgs=[]
        agent=LocalAgent(Path(folder), 'test', 'http://127.0.0.1:11434',
                         lambda k,v:msgs.append((k,v)),lambda n,d:approve,
                         threading.Event(),max_steps=max_steps)
        return agent,msgs

    def test_non_action_answer(self):
        with tempfile.TemporaryDirectory() as folder:
            a,msgs=self.build(folder)
            with patch.object(a,'_ask_model',return_value={'content':'مرحباً','tool_calls':[]}):
                a.execute_task('ما اسمك؟')
            self.assertIn(('answer','مرحباً'),msgs)
            self.assertEqual(msgs[-1][0],'done')

    def test_action_does_not_stop_at_greeting(self):
        with tempfile.TemporaryDirectory() as folder:
            a,msgs=self.build(folder)
            responses=[
                {'content':'أهلاً، كيف أساعدك؟', 'tool_calls':[]},
                {'content':'', 'tool_calls':[
                    {'id':'call_1','function':{'name':'write_file','arguments':json.dumps({'path':'app.py','content':'print(123)'})}}]},
                {'content':'تم إنشاء app.py','tool_calls':[]}
            ]
            with patch.object(a,'_ask_model',side_effect=responses) as mock:
                a.execute_task('أنشئ برنامج حسابات')
            self.assertEqual((Path(folder)/'app.py').read_text(), 'print(123)')
            self.assertIn(('answer','تم إنشاء app.py'),msgs)
            self.assertEqual(mock.call_count,3)
            self.assertTrue(any('محاولة متابعة' in v for k,v in msgs if k=='warning'))

    def test_no_tools_means_no_false_completion(self):
        with tempfile.TemporaryDirectory() as folder:
            a,msgs=self.build(folder)
            with patch.object(a,'_ask_model',return_value={'content':'سأعمل عليه','tool_calls':[]}):
                a.execute_task('أنشئ برنامج حسابات')
            self.assertFalse(any(k=='answer' for k,v in msgs))
            self.assertTrue(any('لم ينفذ' in v for k,v in msgs if k=='error'))

    def test_approval_denied(self):
        with tempfile.TemporaryDirectory() as folder:
            a,msgs=self.build(folder,approve=False)
            responses=[
                {'content':'','tool_calls':[{'id':'call_2','function':{'name':'write_file','arguments':{'path':'secret.txt','content':'x'}}}]},
                {'content':'أحتاج موافقتك','tool_calls':[]},
                {'content':'أحتاج موافقتك','tool_calls':[]},
            ]
            with patch.object(a,'_ask_model',side_effect=responses):
                a.execute_task('أنشئ ملف secret.txt')
            self.assertFalse((Path(folder)/'secret.txt').exists())
            self.assertEqual(msgs[-1][0],'done')

    def test_api_schema_and_tool_calls(self):
        with tempfile.TemporaryDirectory() as folder:
            a,_=self.build(folder)
            result={'choices':[{'message':{'role':'assistant','content':'','tool_calls':[
                {'id':'call_test','type':'function','function':{'name':'list_files','arguments':'{"path":"."}'}}
            ]}}]}
            with patch.object(a,'_post',return_value=result) as spy:
                out=a._ask_model([{'role':'user','content':'list files'}],select_tools('أنشئ برنامج'),force_tool=True)
                payload=spy.call_args.args[0]
                self.assertNotIn('tool_choice',payload)  # Ollama OpenAI compatibility does not support it
                self.assertNotIn('reasoning_effort',payload)
                self.assertEqual(out['tool_calls'][0]['id'],'call_test')

    def test_history_preserves_tool_ids(self):
        with tempfile.TemporaryDirectory() as folder:
            a,_=self.build(folder)
            responses=[
                {'content':'','tool_calls':[{'id':'call_hello','function':{'name':'write_file','arguments':{'path':'hello.py','content':'print(1)'}}}]},
                {'content':'تم التنفيذ','tool_calls':[]},
            ]
            snapshots=[]
            def fake_ask(messages,tools,force_tool=False):
                snapshots.append(messages)
                return responses.pop(0)
            with patch.object(a,'_ask_model',side_effect=fake_ask):
                a.execute_task('أنشئ ملف hello.py')
            assistant=snapshots[1][2]
            tool=snapshots[1][3]
            self.assertEqual(assistant['tool_calls'][0]['id'],tool['tool_call_id'])

    def test_tool_selection_for_code(self):
        names={t['function']['name'] for t in select_tools('أنشئ برنامج حسابات وديون')}
        self.assertIn('write_file',names)
        self.assertNotIn('desktop_click',names)
        self.assertNotIn('browser_open',names)
        self.assertTrue(action_intent('أنشئ برنامج'))
        self.assertTrue(requires_write('أنشئ برنامج'))

if __name__=='__main__': unittest.main()
