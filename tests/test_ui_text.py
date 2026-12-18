import ast
import unittest
from pathlib import Path
from ui_text import bidi_safe, primarily_arabic, normalize_message


class ArabicTextTests(unittest.TestCase):
    def test_arabic_detection(self):
        self.assertTrue(primarily_arabic('الوكيل الذكي SmartAgent'))
        self.assertFalse(primarily_arabic('SmartAgent qwen3.5:9b'))

    def test_technical_segments_are_isolated(self):
        result = bidi_safe('أنشئ hello.py في C:\\Users\\LTC\\Demo')
        self.assertIn('\u2066hello.py\u2069', result)
        self.assertIn('\u2066C:\\Users\\LTC\\Demo\u2069', result)

    def test_model_and_urls(self):
        result = bidi_safe('النموذج qwen3.5:9b-q4_K_M عبر http://127.0.0.1:11434')
        self.assertIn('\u2066qwen3.5:9b-q4_K_M\u2069', result)
        self.assertIn('\u2066http://127.0.0.1:11434\u2069', result)

    def test_empty_text_not_mutated(self):
        self.assertEqual(bidi_safe(''), '')
        self.assertEqual(bidi_safe('hello.py'), 'hello.py')

    def test_crlf_normalization(self):
        self.assertEqual(normalize_message('  مرحباً\r\nالوكيل  '), 'مرحباً\nالوكيل')

    def test_web_composer_clears_after_server_accepts(self):
        script = (Path(__file__).resolve().parents[1] / 'webui' / 'app.js').read_text(encoding='utf-8')
        self.assertLess(script.index("await post('/api/start',values)"), script.index("field.value='';field.focus();"))
        self.assertIn("event.key==='Enter'", script)
        self.assertIn('event.shiftKey', script)


if __name__ == '__main__':
    unittest.main()
