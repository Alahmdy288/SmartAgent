import json, tempfile, threading, unittest
from pathlib import Path
from unittest.mock import patch
from agent_core import LocalAgent, select_tools, action_intent
from agent_tools import AgentTools
from workflow_engine import WorkJournal, task_kind
from tool_results import CommandResult
from skill_agents import SPECIALISTS, validate_findings

class EngineV100(unittest.TestCase):
    def make(self,root,steps=6):
        events=[]; approvals=[]
        a=LocalAgent(root,'mock','http://127.0.0.1:11434',lambda k,v:events.append((k,v)),
                     lambda n,d:approvals.append((n,d)) or True,threading.Event(),max_steps=steps)
        return a,events,approvals
    def test_exact_arabic_prompt_read_only(self):
        q='استخدم كل المهارات المتاحة وقم بفحص البرنامج وقدم اقتراحات للتحسين والتطوير'
        self.assertEqual(task_kind(q),'review'); self.assertTrue(action_intent(q))
        names={x['function']['name'] for x in select_tools(q)}
        self.assertEqual(names,{'project_overview','list_files','read_file'})
    def test_hidden_tools_blocked_before_approval(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'a.py').write_text('pass')
            a,ev,ap=self.make(root,3)
            answer={'content':'','tool_calls':[{'id':'x','function':{'name':'write_file','arguments':{'path':'other.py','content':'oops'}}}]}
            with patch.object(a,'_ask_model',return_value=answer):a.execute_task('افحص المشروع دون تعديل')
            self.assertFalse((root/'other.py').exists());self.assertFalse(ap); self.assertNotEqual(a.last_outcome,'completed')
    def test_result_cannot_lie_about_tests(self):
        with tempfile.TemporaryDirectory() as d:
            j=WorkJournal('اختبر البرنامج',Path(d))
            j.record('run_command',{},CommandResult('رمز الخروج: 0',exit_code=5,argv=['python','-m','unittest'],is_test=True),True)
            j.record('run_command',{},CommandResult('version',exit_code=0,argv=['python','--version']),True)
            self.assertTrue(j.verification_gap(True));self.assertFalse(j.test_ok)
            j.record('run_command',{},CommandResult('OK',exit_code=0,argv=['pytest'],is_test=True),True)
            self.assertTrue(j.verification_gap(True))
    def test_file_markers_and_resume_hash(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);f=root/'a.py';f.write_text('100: text\nسطر طويل مقتطع')
            t=AgentTools(root);j=WorkJournal('راجع المشروع',root)
            r=t.read_file('a.py');j.record('read_file',{'path':'a.py'},r,True)
            self.assertEqual(j.read_totals['a.py'],2);self.assertIn('a.py',j.read_complete)
            f.write_text('changed')
            k=WorkJournal('راجع المشروع',root,j.snapshot());self.assertNotIn('a.py',k.read_complete)
    def test_inventory_and_delivery(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'tests').mkdir()
            for i in range(21):(root/'tests'/f't{i}.py').write_text('pass')
            (root/'index.html').write_text('<p>hello</p>');(root/'x.bat').write_text('echo hi')
            t=AgentTools(root);j=WorkJournal('راجع المشروع',root)
            j.record('project_overview',{},t.project_overview(),True)
            self.assertEqual(len(j.review_targets()),23)
            for p in j.review_targets():
                r=t.read_file(p);j.record('read_file',{'path':p},r,True)
            self.assertTrue(j.review_coverage()[0]);self.assertFalse(j.delivery_coverage())
            for p in j.review_targets():j.mark_delivered(t.read_file(p))
            self.assertTrue(j.delivery_coverage())
    def test_failed_read_never_completed(self):
        with tempfile.TemporaryDirectory() as d:
            a,ev,_=self.make(Path(d))
            call={'content':'','tool_calls':[{'id':'x','function':{'name':'read_file','arguments':{'path':'missing.py'}}}]}
            with patch.object(a,'_ask_model',side_effect=[call]+[{'content':'تمت القراءة'}]*5):a.execute_task('اقرأ الملف missing.py')
            self.assertNotEqual(a.last_outcome,'completed')
    def test_archive_does_not_clear_review_failure(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'main.py').write_text('pass')
            a,ev,ap=self.make(root,10)
            with patch.object(a,'_ask_model',return_value={'content':'تم','tool_calls':[]}):a.execute_task('راجع المشروع وارسل المشروع ZIP')
            self.assertTrue(any(k=='artifact' for k,v in ev));self.assertNotEqual(a.last_outcome,'completed')
    def test_specialists_are_separate_requests(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'a.py').write_text('pass')
            a,ev,ap=self.make(root,10)
            roles=[]
            report='نتيجة مراجعة a.py: لا توجد مشكلة مؤكدة في المصدر القصير. أقترح تحسين الاختبارات ومراجعة حدود الثقة. لم أشغّل أي اختبار، ونطاق التقرير مقتصر على المقطع المتوفر. '+('هذه ملاحظة وليست ادعاء تنفيذ. '*3)
            def reply(msg, tools, force_tool=False):
                if not tools:
                    roles.append(msg[0]['content']);return {'content':'[]'}
                return {'content':report}
            with patch.object(a,'_ask_model',side_effect=reply):a.execute_task('راجع المشروع باستخدام جميع المهارات')
            self.assertGreaterEqual(len(roles),4)
            self.assertEqual(a.last_outcome,'completed')
            self.assertTrue(any('تحليلات الأدوار المتخصصة' in v for k,v in ev if k=='audit'))
    def test_specialist_invalid_lines_rejected(self):
        self.assertIsNone(validate_findings({'content':'[{"line":99,"finding":"x"}]'},SPECIALISTS[0],'a.py',1,3))
    def test_stop_model_wait(self):
        import time
        with tempfile.TemporaryDirectory() as d:
            a,ev,_=self.make(Path(d))
            def slow(*args,**kwargs):time.sleep(0.5);raise OSError('mock')
            with patch('http.client.HTTPConnection.request',side_effect=slow):
                threading.Timer(0.05,a.stop_event.set).start()
                start=time.monotonic()
                with self.assertRaisesRegex(Exception,'أوقف'):a._post({})
                self.assertLess(time.monotonic()-start,0.4)

if __name__=='__main__':unittest.main()
