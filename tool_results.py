"""Trusted tool metadata stays separate from user/model/file/stdout text."""
from __future__ import annotations

class ReadResult(str):
    def __new__(cls, content: str, *, path: str, sha256: str, start_line: int,
                end_line: int, total_lines: int, truncated: bool=False,
                next_line: int|None=None):
        value = super().__new__(cls, content)
        value.path, value.sha256 = path, sha256
        value.start_line, value.end_line, value.total_lines = start_line, end_line, total_lines
        value.truncated, value.next_line = truncated, next_line
        value.metadata = dict(kind='read', content=content, path=path, start=start_line,
                              end=end_line, total=total_lines, sha256=sha256,
                              truncated=truncated, next_line=next_line)
        return value

class CommandResult(str):
    def __new__(cls, stdout: str, *, exit_code: int|None, timed_out: bool=False,
                cancelled: bool=False, argv=(), is_test: bool=False,
                output_limited: bool=False):
        prefix = ('أُوقفت العملية بناءً على طلب المستخدم' if cancelled else
                  'انتهت المهلة وأُوقفت العملية' if timed_out else
                  'تجاوزت العملية حد المخرجات وأُوقفت' if output_limited else
                  f'رمز الخروج: {exit_code}')
        content = prefix + '\n' + stdout
        value = super().__new__(cls, content)
        value.stdout, value.exit_code = stdout, exit_code
        value.timed_out, value.cancelled = timed_out, cancelled
        value.argv, value.is_test = tuple(argv), is_test
        value.output_limited = output_limited
        value.metadata = dict(kind='command', content=content, exit_code=exit_code,
                              timed_out=timed_out, cancelled=cancelled, argv=list(argv),
                              is_test=is_test, output_limited=output_limited)
        return value
