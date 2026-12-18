"""Regression tests for the review log supplied by the user."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from workflow_engine import WorkJournal
from tool_results import ReadResult
from agent_core import LocalAgent


class ReviewReliabilityTests(unittest.TestCase):
    def setup_flutter(self, root):
        for folder in ('lib', 'test'):
            (root / folder).mkdir(exist_ok=True)
        files = {
            'README_AR.md': 'دليل مشروع كلمات المرور',
            'pubspec.yaml': 'name: password_manager_android\nversion: 1.1.7+7',
            'lib/main.dart': '\n'.join('void main() {} // line %d' % n for n in range(1, 190)),
            'lib/vault_crypto.dart': 'class VaultCrypto {}',
            'lib/vault_store.dart': 'class VaultStore {}',
            'lib/app_settings.dart': 'class AppSettings {}',
            'lib/biometric_unlock.dart': 'class BiometricUnlock {}',
            'lib/locale_text.dart': 'const labels = {};',
            'lib/settings_screen.dart': 'class Settings {}',
            'test/vault_crypto_test.dart': 'void main() {}',
            'test/vault_store_test.dart': 'void main() {}',
            'test/widget_test.dart': 'void main() {}',
            'test/windows_record_fields_test.dart': 'void main() {}',
        }
        for path, text in files.items():
            (root/path).write_text(text,encoding='utf-8')
        return files

    def test_regression_seven_files_is_not_a_full_review(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            self.setup_flutter(root)
            j=WorkJournal('راجع المشروع',root)
            from agent_tools import AgentTools
            tools=AgentTools(root)
            j.record('project_overview',{},tools.project_overview(),True)
            seven=('README_AR.md','pubspec.yaml','lib/main.dart','lib/vault_crypto.dart',
                   'lib/vault_store.dart','test/vault_crypto_test.dart','test/vault_store_test.dart')
            for name in seven:
                value=tools.read_file(name)
                j.record('read_file',{'path':name},value,True)
            ok,gap=j.review_coverage()
            self.assertFalse(ok, 'Seven files must not satisfy complete project review')
            self.assertIn('lib/app_settings.dart',gap)
            self.assertIn('test/widget_test.dart',j.review_targets())
            self.assertFalse(j.review_report_valid('انتهت المراجعة.'))
            self.assertNotIn('lib/main.dart',j.read_complete)
            self.assertIn('lib/main.dart',j.report())
            self.assertIn('مقاطع فقط',j.report())

    def test_real_read_cursors_and_restore(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);self.setup_flutter(root)
            from agent_tools import AgentTools
            tools=AgentTools(root)
            j=WorkJournal('راجع المشروع',root)
            first=tools.read_file('lib/main.dart',start_line=1,max_lines=200)
            self.assertIn('أكمل القراءة من start_line=',first)
            j.record('read_file',{'path':'lib/main.dart','start_line':1,'max_lines':200},first,True)
            self.assertLess(j.reads['lib/main.dart'],200)
            self.assertNotIn('lib/main.dart',j.read_complete)
            restored=WorkJournal('راجع المشروع',root,j.snapshot())
            self.assertEqual(restored.reads,j.reads)
            self.assertFalse(restored.review_report_valid('مراجعة lib/main.dart: توجد مشكلة. '*20))
            next_line=restored.reads['lib/main.dart']+1
            other=tools.read_file('lib/main.dart',start_line=next_line,max_lines=200)
            restored.record('read_file',{'path':'lib/main.dart','start_line':next_line},other,True)
            self.assertGreater(restored.reads['lib/main.dart'],j.reads['lib/main.dart'])

    def test_model_generic_reply_falls_back_to_actual_read_and_never_fake_completes(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);self.setup_flutter(root)
            events=[]
            agent=LocalAgent(root,'test','http://127.0.0.1:11434',lambda k,v:events.append((k,v)),
                             lambda a,d: True,threading.Event(),max_steps=6)
            with patch.object(agent,'_ask_model',return_value={'content':'تمت المراجعة','tool_calls':[]}):
                agent.execute_task('راجع المشروع الحالي مراجعة فنية حقيقية')
            self.assertEqual(agent.last_outcome,'partial')
            checkpoint=[json.loads(v) for k,v in events if k=='checkpoint' and v][-1]
            self.assertGreaterEqual(len(checkpoint['reads']),1)
            self.assertLess(len(checkpoint['reads']),len(WorkJournal('راجع المشروع',root,checkpoint).review_targets()))
            self.assertFalse(any(k=='checkpoint' and not v for k,v in events))
            self.assertTrue(any(k=='progress' and 'استكشاف تلقائي' in v for k,v in events))

    def test_report_must_disclose_partial_files(self):
        with tempfile.TemporaryDirectory() as d:
            j=WorkJournal('راجع المشروع',Path(d))
            j.record('read_file',{'path':'lib/main.dart','start_line':1},
                     ReadResult('1: sample',path='lib/main.dart',sha256='fixture',start_line=1,end_line=1,total_lines=500),True)
            base=('تقرير lib/main.dart: ملاحظة مهمة؛ يوصى بزيادة تغطية الاختبارات. '
                  'هناك تحسين مطلوب للتعامل مع الحالات غير المتوقعة. '*4)
            self.assertFalse(j.review_report_valid(base))
            self.assertTrue(j.review_report_valid(base+' تم فحص جزء من الملف فقط، ولم تُقرأ بقية الأسطر.'))

if __name__=='__main__': unittest.main()

class ReadOnlyReviewTests(unittest.TestCase):
    def test_review_hides_writing_tools(self):
        from agent_core import select_tools, requires_write
        request='راجع المشروع مراجعة فنية حقيقية ولا تعدّل أي ملف في هذه المرحلة'
        self.assertFalse(requires_write(request))
        tools={x['function']['name'] for x in select_tools(request)}
        self.assertIn('read_file',tools)
        self.assertIn('project_overview',tools)
        self.assertNotIn('write_file',tools)
        self.assertNotIn('replace_text',tools)
        self.assertNotIn('create_archive',tools)
