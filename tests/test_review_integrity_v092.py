"""Verify that review completion is grounded in actual read ranges."""
import tempfile
import threading
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_tools import AgentTools
from agent_core import LocalAgent
from workflow_engine import WorkJournal
from tool_results import ReadResult


class ReviewIntegrityTests(unittest.TestCase):
    def make_project(self, root):
        (root/'lib').mkdir();(root/'test').mkdir()
        files=['README_AR.md','pubspec.yaml']+[f'lib/code_{i}.dart' for i in range(7)]+[f'test/code_{i}_test.dart' for i in range(4)]
        for p in files:
            file=root/p
            file.write_text('\n'.join(f'{i}: content {p} more text ' * 2 for i in range(1,160)), encoding='utf8')
        return files

    def test_nine_opened_of_thirteen_with_partial_cannot_complete(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);files=self.make_project(root)
            tools=AgentTools(root)
            journal=WorkJournal('راجع المشروع',root)
            journal.record('project_overview',{},tools.project_overview(),True)
            for p in files[:9]:
                part=tools.read_file(p)
                journal.record('read_file',{'path':p},part,True)
            full,partial,total=journal.review_progress()
            self.assertEqual(total,13)
            self.assertEqual(full,0)
            self.assertEqual(partial,9)
            self.assertFalse(journal.review_coverage()[0])
            self.assertIn('0/13', journal.report())
            self.assertTrue(journal.next_review_read()[1]>1)

    def test_out_of_order_end_chunk_does_not_mean_complete(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            f=root/'lib.dart'
            f.write_text('\n'.join('a'*45 for i in range(121)),encoding='utf8')
            tools=AgentTools(root)
            j=WorkJournal('راجع المشروع',root)
            tail=tools.read_file('lib.dart',start_line=100,max_lines=50)
            self.assertNotIn('أكمل القراءة من start_line',tail)
            j.record('read_file',{'path':'lib.dart','start_line':100},tail,True)
            self.assertNotIn('lib.dart',j.read_complete)
            self.assertEqual(j.read_ranges['lib.dart'],[[100,121]])
            self.assertEqual(j.read_totals['lib.dart'],121)
            self.assertEqual(j.reads['lib.dart'],121)

    def test_range_merge_with_checkpoint_restoration(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            f=root/'main.dart'
            f.write_text('\n'.join('void go(){}; // '+str(i)+('x'*45) for i in range(101)),encoding='utf8')
            tools=AgentTools(root)
            j=WorkJournal('راجع المشروع',root)
            first=tools.read_file('main.dart',start_line=1,max_lines=100)
            j.record('read_file',{'path':'main.dart','start_line':1},first,True)
            self.assertNotIn('main.dart',j.read_complete)
            snap=j.snapshot()
            k=WorkJournal('راجع المشروع',root,snap)
            self.assertEqual(k.read_ranges,j.read_ranges)
            for _ in range(10):
                if 'main.dart' in k.read_complete:break
                _,pos=('main.dart',k.read_ranges['main.dart'][0][1]+1)
                chunk=tools.read_file('main.dart',start_line=pos,max_lines=100)
                k.record('read_file',{'path':'main.dart','start_line':pos},chunk,True)
            self.assertIn('main.dart',k.read_complete)
            self.assertEqual(k.read_ranges['main.dart'],[[1,101]])

    def test_old_checkpoint_does_not_launder_false_completions(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            prior={'workspace':str(root.resolve()),'reads':{'main.dart':500},
                   'read_complete':['main.dart'],'tools_run':50}
            j=WorkJournal('راجع المشروع',root,prior)
            self.assertEqual(j.reads,{})
            self.assertEqual(j.read_complete,[])
            self.assertTrue(j.errors)

    def test_false_fully_examined_heading_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            j=WorkJournal('راجع المشروع',root)
            text='1: some code\n[ملف طويل: إجمالي 120 سطر، أكمل القراءة من start_line=2]'
            j.record('read_file',{'path':'lib/main.dart','start_line':1},ReadResult(text,path='lib/main.dart',sha256='fixture',start_line=1,end_line=1,total_lines=120),True)
            report=('## الملفات التي تم فحصها بالكامل\n### lib/main.dart\n'
                    'فحص الكود والفحص كشف مشكلة. أقترح تحسين العمل مع التفاصيل الدقيقة. '\
                    'ملاحظة: قرأت جزءاً من الملف فقط. '*8)
            self.assertFalse(j.review_report_valid(report))

    def test_agent_auto_continues_partially_opened_files(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);self.make_project(root)
            tools=AgentTools(root)
            j=WorkJournal('راجع المشروع',root)
            j.record('project_overview',{},tools.project_overview(),True)
            for file in j.review_targets():
                j.record('read_file',{'path':file,'start_line':1},tools.read_file(file),True)
            original=dict(j.reads)
            outputs=[]
            agent=LocalAgent(root,'local','http://localhost:11434',lambda k,v:outputs.append((k,v)),
                             lambda n,a:False,threading.Event(),max_steps=2)
            agent.resume_context=j.snapshot()
            with patch.object(agent,'_ask_model',return_value={'content':'هذا تقرير جزئي','tool_calls':[]}):
                agent.execute_task('تابع المهمة')
            self.assertEqual(agent.last_outcome,'partial')
            state=[json.loads(v) for k,v in outputs if k=='checkpoint' and v][-1]
            self.assertTrue(any(state['reads'][p]>original[p] for p in original))
            self.assertTrue(any(k=='progress' and 'استكمال فعلي' in v for k,v in outputs))
            self.assertIn('read_ranges',state)

if __name__ == '__main__': unittest.main()
