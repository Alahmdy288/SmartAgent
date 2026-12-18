import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_core import LocalAgent
from chat_store import ChatStore
from web_ui import AgentSession
from workflow_engine import WorkJournal
from agent_tools import AgentTools


class JournalTests(unittest.TestCase):
    def test_review_requires_actual_code_and_test_read(self):
        with tempfile.TemporaryDirectory() as d:
            j=WorkJournal('راجع المشروع',Path(d))
            j.record('project_overview',{},json.dumps({'tree_preview':['README_AR.md','lib/main.dart','test/widget_test.dart']}),True)
            self.assertFalse(j.review_coverage()[0])
            root=Path(d); (root/'lib').mkdir(); (root/'test').mkdir()
            for p in ('README_AR.md','lib/main.dart','test/widget_test.dart'):(root/p).write_text('source')
            tools=AgentTools(root)
            j.record('read_file',{'path':'README_AR.md'},tools.read_file('README_AR.md'),True)
            j.record('read_file',{'path':'lib/main.dart'},tools.read_file('lib/main.dart'),True)
            self.assertFalse(j.review_coverage()[0])
            j.record('read_file',{'path':'test/widget_test.dart'},tools.read_file('test/widget_test.dart'),True)
            self.assertTrue(j.review_coverage()[0])

    def test_changes_need_verification_and_are_not_test_claims(self):
        with tempfile.TemporaryDirectory() as d:
            j=WorkJournal('أنشئ تطبيق',Path(d))
            j.record('write_file',{'path':'main.py'},'تم حفظ main.py',True)
            self.assertIn('لم تتحقق',j.verification_gap())
            Path(d,'main.py').write_text('source')
            j.record('read_file',{'path':'main.py'},AgentTools(Path(d)).read_file('main.py'),True)
            self.assertEqual(j.verification_gap(),'')
            self.assertFalse(j.test_ok)

    def test_checkpoint_is_scoped_to_workspace(self):
        with tempfile.TemporaryDirectory() as d:
            a=Path(d)/'a';b=Path(d)/'b'
            j=WorkJournal('راجع المشروع',a)
            a.mkdir();b.mkdir();(a/'README.md').write_text('hello')
            j.record('read_file',{'path':'README.md'},AgentTools(a).read_file('README.md'),True)
            restored=WorkJournal('راجع المشروع',a,j.snapshot())
            ignored=WorkJournal('راجع المشروع',b,j.snapshot())
            self.assertIn('README.md',restored.reads)
            self.assertNotIn('README.md',ignored.reads)

    def test_isolated_per_chat_checkpoint_and_deletion(self):
        with tempfile.TemporaryDirectory() as d:
            store=ChatStore(Path(d)/'database.sqlite3')
            c1=store.create_chat()['id'];c2=store.create_chat()['id']
            store.save_checkpoint(c1,{'request':'برنامج أ','workspace':d,'reads':{}})
            self.assertEqual(store.get_checkpoint(c1)['request'],'برنامج أ')
            self.assertIsNone(store.get_checkpoint(c2))
            store.delete_chat(c1)
            self.assertIsNone(store.get_checkpoint(c1))


class CoreWorkflowTests(unittest.TestCase):
    def test_review_scans_actual_project_then_reads_and_completes(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'README_AR.md').write_text('المشروع',encoding='utf8')
            (root/'pubspec.yaml').write_text('name: app',encoding='utf8')
            (root/'lib').mkdir();(root/'test').mkdir()
            (root/'lib/main.dart').write_text('void main() {}',encoding='utf8')
            (root/'test/widget_test.dart').write_text('void main() {}',encoding='utf8')
            notices=[]
            agent=LocalAgent(root,'local','http://127.0.0.1:11434',lambda k,v:notices.append((k,v)),lambda n,d:True,threading.Event(),max_steps=6)
            calls=[{'content':'','tool_calls':[{'id':'1','function':{'name':'read_file','arguments':{'path':'README_AR.md'}}}]},
                   {'content':'','tool_calls':[{'id':'2','function':{'name':'read_file','arguments':{'path':'lib/main.dart'}}}]},
                   {'content':'','tool_calls':[{'id':'3','function':{'name':'read_file','arguments':{'path':'test/widget_test.dart'}}}]},
                   {'content':'','tool_calls':[{'id':'4','function':{'name':'read_file','arguments':{'path':'pubspec.yaml'}}}]},
                   {'content':('نتائج المراجعة: قرأت README_AR.md وlib/main.dart وtest/widget_test.dart. '
                              'لا توجد مشكلة مؤكدة في العينات القصيرة المقروءة. أقترح تحسين الاختبارات لقياس حالات الإدخال الخاطئة، '
                              'وفحص جودة رسائل الأخطاء، والتحقق من التوافق بين الإعدادات والتشغيل. لم أشغل اختبارات Flutter فعلياً؛ '
                              'يجب إجراء flutter analyze وflutter test بإذن المستخدم قبل الحكم على البناء النهائي.'),'tool_calls':[]}]
            with patch.object(agent,'_ask_model',side_effect=calls) as spy:
                agent.execute_task('راجع المشروع الحالي، اقرأ README والكود والاختبارات')
            self.assertEqual(agent.last_outcome,'completed')
            self.assertTrue(any(k=='plan' for k,_ in notices))
            self.assertTrue(any(k=='audit' and 'README_AR.md' in x for k,x in notices))
            self.assertTrue(any(k=='checkpoint' and x=='' for k,x in notices))
            self.assertIn('lib/main.dart',spy.call_args.args[0][-1]['content'])

    def test_no_fake_review_success_if_tests_unread(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); (root/'README_AR.md').write_text('intro');(root/'lib').mkdir();(root/'test').mkdir()
            (root/'lib/main.dart').write_text('code');(root/'test/unit.dart').write_text('test')
            notices=[]
            agent=LocalAgent(root,'local','http://127.0.0.1:11434',lambda k,v:notices.append((k,v)),lambda n,d:True,threading.Event(),max_steps=3)
            calls=[{'content':'','tool_calls':[{'id':'1','function':{'name':'read_file','arguments':{'path':'README_AR.md'}}}]},
                   {'content':'','tool_calls':[{'id':'2','function':{'name':'read_file','arguments':{'path':'lib/main.dart'}}}]},
                   {'content':'تم','tool_calls':[]}]
            with patch.object(agent,'_ask_model',side_effect=calls):
                agent.execute_task('راجع المشروع الحالي')
            self.assertEqual(agent.last_outcome,'partial')
            snapshots=[json.loads(x) for k,x in notices if k=='checkpoint' and x]
            self.assertTrue(snapshots)
            self.assertIn('lib/main.dart',snapshots[-1]['reads'])
            self.assertFalse(any(k=='checkpoint' and x=='' for k,x in notices))


class AutoContinueTests(unittest.TestCase):
    def test_session_continues_and_clears_checkpoint_after_success(self):
        with tempfile.TemporaryDirectory() as d:
            rounds=[]
            class FakeRoundAgent:
                def __init__(self,workspace,model,endpoint,notify,approve,stop_event,max_steps):
                    self.notify=notify;self.last_outcome='partial';self.resume_context=None
                def execute_task(self,request):
                    rounds.append((request,self.resume_context))
                    if len(rounds)==1:
                        self.notify('checkpoint',json.dumps({'request':'راجع المشروع','workspace':str(Path(d,'work').resolve()),
                            'kind':'review','reads':{'README.md':5},'writes':[],'tested':[],'archives':[]},ensure_ascii=False))
                    else:
                        self.last_outcome='completed'
                        self.notify('checkpoint','')
                        self.notify('answer','تم استكمال العمل مع الأدلة')
            session=AgentSession(Path(d)/'config.json',agent_factory=FakeRoundAgent)
            cid=session.default_chat_id
            values={'chat_id':cid,'message':'راجع المشروع','ollama_url':'http://127.0.0.1:11434',
                'model':'local','workspace':str(Path(d,'work')),'max_steps':10,'auto_continue':True}
            session.start_task(values)
            for _ in range(100):
                if not session.busy:break
                time.sleep(.02)
            self.assertFalse(session.busy)
            self.assertEqual(len(rounds),2)
            self.assertIsNotNone(rounds[1][1])
            self.assertIsNone(session.store.get_checkpoint(cid))
            self.assertTrue(any(x['type']=='answer' for x in session.get_state(chat_id=cid)['events']))


if __name__=='__main__': unittest.main()
