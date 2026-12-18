"""Public, verifiable workflow state for SmartAgent.

No chain-of-thought is stored. Only user request, high-level phases, file paths,
checks, tool outcomes and small, non-secret summaries are kept for resumption.
"""
from __future__ import annotations

import json
import hashlib
import re
from pathlib import Path


def task_kind(request: str) -> str:
    text = request.lower()
    if any(w in text for w in ('راجع', 'مراجعة', 'دقق', 'دقّق', 'افحص', 'فحص البرنامج', 'فحص المشروع', 'بفحص', 'تدقيق', 'review', 'حلل المشروع', 'تحليل المشروع', 'audit', 'code review')):
        return 'review'
    if any(w in text for w in ('أنشئ', 'انشئ', 'اكتب برنامج', 'عدل', 'عدّل', 'أصلح', 'اصلح', 'ابنِ', 'سوي', 'سوّي', 'تطوير', 'طبق', 'نفذ')):
        return 'development'
    if any(w in text for w in ('ابحث', 'بحث', 'موقع', 'الويب', 'الإنترنت', 'الانترنت', 'web')):
        return 'research'
    return 'general'


PHASES = {
    'review': ['فهرسة المشروع وتحديد الملفات الصحيحة', 'قراءة الإعدادات والكود والاختبارات', 'تحديد المشكلات بأدلة ومسارات ملفات', 'تقرير يوضح ما فُحص وما لم يُفحص'],
    'development': ['فحص الملفات والمتطلبات الموجودة', 'تخطيط التغييرات المطلوبة', 'تنفيذ التعديلات بعد الموافقة', 'اختبار أو قراءة المخرجات للتحقق', 'تسليم النتيجة والأرشيف عند الطلب'],
    'research': ['تحديد السؤال ومصادر البحث', 'جمع المعلومات والتحقق من المصادر', 'عرض النتيجة مع بيان الحدود'],
    'general': ['فهم المطلوب', 'استخدام الأدوات اللازمة', 'التحقق من النتيجة', 'تقديم ملخص واضح'],
}


class WorkJournal:
    def __init__(self, request: str, workspace: Path, prior: dict | None = None):
        self.request = request.strip()[:5000]
        self.workspace = str(Path(workspace).resolve())
        self.kind = task_kind(request)
        self.steps = list(PHASES[self.kind])
        self.reads: dict[str, int] = {}
        # A file is read completely only when the actual tool output has no continuation marker.
        # Previewing the first 50 lines of main.dart is not a full review of that file.
        self.read_complete: list[str] = []
        # Verified contiguous line ranges, rather than a guess based on the
        # last read. A read of lines 90-110 alone does not prove 1-89 were read.
        self.read_ranges: dict[str, list[list[int]]] = {}
        self.read_totals: dict[str, int] = {}
        self.read_truncated_lines: list[str] = []
        self.read_hashes = {}
        self.delivered_ranges = {}
        self.inventory_truncated = False
        self.excluded_files = []
        self.discovered_count = 0
        self.successful_tools = []
        self.failed_tools = []
        self.failed_calls = {}
        self.test_results = {}
        self.skill_findings = []
        self.writes: list[str] = []
        self.verified: list[str] = []
        self.tested: list[str] = []
        self.test_ok: list[str] = []
        self.archives: list[str] = []
        self.errors: list[str] = []
        self.tools_run = 0
        self.available_files: list[str] = []
        if prior and prior.get('workspace') == self.workspace:
            for key in ('writes','verified','archives','errors','available_files','successful_tools','failed_tools','excluded_files','skill_findings'):
                items = prior.get(key, [])
                if isinstance(items,list):
                    setattr(self,key,items[:20000] if key=='skill_findings' else items[:4000])
            self.tools_run = max(0,int(prior.get('tools_run',0)))
            self.discovered_count = int(prior.get('discovered_count',len(self.available_files)))
            self.inventory_truncated = bool(prior.get('inventory_truncated',False))
            if prior.get('schema') == 2:
                self.failed_calls = dict(prior.get('failed_calls',{}))
                self.test_results = dict(prior.get('test_results',{}))
                self._derive_tests()
                for path, digest in prior.get('read_hashes',{}).items():
                    if self._current_hash(path) != digest:
                        continue
                    self.read_hashes[path] = digest
                    self.read_totals[path] = prior['read_totals'][path]
                    self.reads[path] = prior['reads'][path]
                    self.read_ranges[path] = prior['read_ranges'][path]
                    self.delivered_ranges[path] = prior.get('delivered_ranges',{}).get(path,[])
                    if path in prior.get('read_truncated_lines',[]):
                        self.read_truncated_lines.append(path)
                    if self._fully_read(path):
                        self.read_complete.append(path)
            elif prior.get('reads'):
                self.errors.append('نقطة الاستئناف قديمة؛ أعيد فحص نطاقات الأسطر لضمان الدقة.')

    def _current_hash(self,path):
        try:
            root=Path(self.workspace)
            f=(root/path).resolve()
            if not f.is_relative_to(root) or f.stat().st_size>500000:
                return None
            return hashlib.sha256(f.read_bytes()).hexdigest()
        except (OSError, ValueError):
            return None

    def _invalidate(self,path):
        self.skill_findings=[f for f in self.skill_findings if f.get('path')!=path]
        for data in (self.read_hashes,self.read_totals,self.reads,self.read_ranges,self.delivered_ranges):
            data.pop(path,None)
        for items in (self.read_complete,self.read_truncated_lines,self.verified):
            if path in items: items.remove(path)

    def revalidate(self):
        for path,digest in list(self.read_hashes.items()):
            if self._current_hash(path)!=digest:
                self._invalidate(path)

    def next_specialist_read(self, roles, blocked=None):
        records={}
        for entry in self.skill_findings:
            try:
                p=entry['path']
                if entry.get('digest')==self.read_hashes.get(p):
                    records.setdefault((p,entry['role']),[]).append([entry['start'],entry['end']])
            except (TypeError,KeyError):
                continue
        for p in self.review_targets():
            if p in (blocked or set()) or p not in self.read_complete:continue
            for role in roles:
                if Path(p).suffix.lower() not in role.extensions and '*' not in role.extensions:continue
                total=self.read_totals[p];pos=1
                ranges=self._merge_ranges(records.get((p,role.name),[]))
                for a,b in ranges:
                    if a>pos:break
                    pos=max(pos,b+1)
                if not ranges or pos<=total:return p,pos
        return None

    def _derive_tests(self):
        self.tested = list(self.test_results)
        self.test_ok = [name for name, ok in self.test_results.items() if ok]

    def mark_delivered(self, result):
        path=getattr(result,'path',None)
        if self.read_hashes.get(path)!=getattr(result,'sha256',None) or not path:
            return
        start,end=result.start_line,result.end_line
        if end>=start:
            self.delivered_ranges[path]=self._merge_ranges(self.delivered_ranges.get(path,[])+[[start,end]])
        elif self.read_totals[path]==0:
            self.delivered_ranges[path]=[[1,0]]

    def delivery_coverage(self):
        for path in self.review_targets():
            ranges=self.delivered_ranges.get(path,[])
            if not ranges or ranges[0][0]!=1 or ranges[0][1]<self.read_totals.get(path,1):
                return False
        return True

    @staticmethod
    def _merge_ranges(ranges: list[list[int]]) -> list[list[int]]:
        merged = []
        for a,b in sorted(ranges):
            if merged and a <= merged[-1][1] + 1:
                merged[-1][1] = max(b, merged[-1][1])
            else:
                merged.append([a,b])
        return merged

    def _fully_read(self, path: str) -> bool:
        ranges = self.read_ranges.get(path, [])
        total = self.read_totals.get(path)
        return (total is not None and bool(ranges) and ranges[0][0] == 1
                and ranges[0][1] >= total and path not in self.read_truncated_lines)

    def next_review_read(self, blocked: set[str] | None = None) -> tuple[str,int] | None:
        """Return the earliest verified gap for any review target."""
        for path in self.review_targets():
            if path in (blocked or set()) or path in self.read_complete:
                continue
            next_line = 1
            for a,b in self.read_ranges.get(path,[]):
                if a > next_line: break
                next_line = max(next_line, b+1)
            total = self.read_totals.get(path)
            if total is not None and next_line > total:
                # Cannot cover a physically truncated giant source line using
                # the text-only read tool. Report it, do not endlessly retry.
                continue
            return path,next_line
        return None

    def review_progress(self) -> tuple[int,int,int]:
        targets=self.review_targets()
        return (sum(p in self.read_complete for p in targets),
                sum(p in self.reads and p not in self.read_complete for p in targets),
                len(targets))

    @property
    def plan_text(self) -> str:
        return '\n'.join(f'{i}. {step}' for i,step in enumerate(self.steps,1))

    def record(self, name: str, args: dict, result, success: bool):
        self.tools_run += 1
        call_key=name+':'+json.dumps(args.get('path',args.get('args',[])),ensure_ascii=False)
        if not success:
            self.failed_calls[call_key]=name
            if name not in self.failed_tools: self.failed_tools.append(name)
            # Do not store arbitrary code or secrets in durable checkpoint logs.
            self.errors.append(f'{name}: {str(result)[:160]}')
            self.errors = self.errors[-12:]
            return
        if name == 'project_overview':
            try:
                info = json.loads(result) if isinstance(result,str) else result
                self.available_files = [str(x) for x in info.get('files',info.get('tree_preview',[])) if isinstance(x,str)][:4000]
                self.discovered_count = info.get('discovered_count',info.get('files_sampled',len(self.available_files)))
                self.excluded_files = info.get('excluded',[])
                self.inventory_truncated = bool(info.get('inventory_truncated',info.get('truncated',False) and 'files' not in info))
            except (ValueError, TypeError, AttributeError):
                pass
        path = str(args.get('path',''))
        if name == 'read_file' and path:
            # Only trusted, out-of-band metadata is accepted, never marker text.
            digest=getattr(result,'sha256',None)
            if not digest:
                self.failed_calls[call_key]=name
                if name not in self.failed_tools:self.failed_tools.append(name)
                self.errors.append('نتيجة قراءة دون بيانات موثوقة')
                return
            path=result.path
            if self.read_hashes.get(path)!=digest:
                self._invalidate(path)
            self.read_hashes[path]=digest
            line,last,total=result.start_line,result.end_line,result.total_lines
            self.read_totals[path]=total
            self.reads[path]=max(self.reads.get(path,0),last)
            self.read_ranges[path]=self._merge_ranges(self.read_ranges.get(path,[])+[[line,last]])
            if result.truncated and path not in self.read_truncated_lines:
                self.read_truncated_lines.append(path)
            if self._fully_read(path):
                if path not in self.read_complete:self.read_complete.append(path)
            elif path in self.read_complete:self.read_complete.remove(path)
            if path in self.writes and path not in self.verified:
                self.verified.append(path)
        elif name in ('write_file','replace_text') and path:
            path=Path(path).as_posix().replace('\\','/')
            self._invalidate(path)
            if path not in self.writes:self.writes.append(path)
            # Tests before changes cannot verify later source.
            self.test_results.clear(); self._derive_tests()
        elif name == 'run_command':
            ok=(getattr(result,'exit_code',None)==0 and not getattr(result,'timed_out',False)
                and not getattr(result,'cancelled',False) and not getattr(result,'output_limited',False))
            if getattr(result,'is_test',False):
                cmd=' '.join(str(x) for x in result.argv)
                self.test_results[cmd]=ok
                self._derive_tests()
            if not ok:
                self.failed_calls[call_key]=name
                if name not in self.failed_tools:self.failed_tools.append(name)
                return
        elif name == 'create_archive':
            if isinstance(result,dict):
                self.archives.append(str(result.get('path',''))[:500])
            elif isinstance(result,str):
                self.archives.append(result[:150])

        if name not in self.successful_tools:self.successful_tools.append(name)
        self.failed_calls.pop(call_key,None)
        if name in self.failed_tools and name not in self.failed_calls.values():self.failed_tools.remove(name)

    def review_targets(self) -> list[str]:
        text_ext={'.dart','.py','.pyw','.js','.jsx','.ts','.tsx','.java','.kt','.kts','.go','.rs','.cs','.cpp','.c','.h','.hpp','.php','.rb','.swift','.html','.htm','.css','.scss','.json','.yaml','.yml','.xml','.toml','.ini','.cfg','.txt','.md','.rst','.bat','.cmd','.ps1','.sh','.sql','.spec','.gradle','.properties','.vue','.svelte','.lock'}
        special={'Dockerfile','Makefile','LICENSE','README'}
        return sorted(dict.fromkeys(p for p in self.available_files
                     if Path(p).suffix.lower() in text_ext or Path(p).name in special),
                     key=lambda p:(0 if Path(p).name.lower().startswith(('readme','requirements','pubspec')) else 1,p))

    def review_coverage(self) -> tuple[bool, str]:
        if self.kind != 'review':
            return True, ''
        targets = self.review_targets()
        if self.inventory_truncated:
            return False, 'الفهرس محدود؛ لا يمكن اعتماد مراجعة المشروع كاملة.'
        if not targets:
            return False, 'لم يتوفر فهرس موثوق للمشروع، فلا يمكن اعتماد مراجعة كاملة.'
        missing = [p for p in targets if p not in self.reads]
        partial = [p for p in targets if p in self.reads and p not in self.read_complete]
        if missing or partial:
            full,part,total = self.review_progress()
            return False, (f'التغطية: {full}/{total} ملفات مكتملة، {part} ملفات جزئية، '
                           f'{len(missing)} لم تُفتح. '
                           + ('مطلوب استكمال: '+', '.join((partial+missing)[:6]) if partial or missing else ''))
        return True, ''

    def review_report_valid(self, content: str) -> bool:
        """Do not mark a review complete on an empty, one-line or generic reply."""
        if self.kind != 'review':
            return True
        text = str(content or '').strip()
        # A useful report must mention inspected files and actual findings or
        # explicit uncertainty. These are *format* checks, not security claims.
        mentioned = any(path in text or Path(path).name in text for path in self.reads)
        findings = any(term in text.lower() for term in
                       ('مشكلة','ملاحظ','اقتراح','توصي','تحسين','ثغرة','نقص',
                        'ملفات لم','لم أقرأ','لم يتم','لا توجد','الفحص','issue','finding','risk'))
        partially_opened = [p for p in self.reads if p not in self.read_complete]
        disclosed = (not partially_opened or any(x in text.lower() for x in
                     ('جزئي', 'مقاطع', 'جزء من', 'لم أقرأ بالكامل', 'لم تُقرأ بالكامل',
                      'لم يتم قراءة كامل', 'باقي الأسطر', 'partially', 'not fully')))
        # If the report claims a partial file was fully reviewed, it cannot
        # be accepted merely because the word "جزئي" appears elsewhere.
        section = re.search(r'(?:الملفات التي تم فحصها بالكامل|الملفات المفحوصة بالكامل|فُحصت بالكامل)(.*?)(?=\n\s*#{1,3}\s|\Z)', text, re.S)
        if section and any((path in section.group(1) or Path(path).name in section.group(1))
                           for path in partially_opened):
            return False
        return len(text) >= 180 and mentioned and findings and disclosed

    def verification_gap(self, asked_for_tests: bool=False) -> str:
        if self.writes and not all(p in self.verified for p in self.writes):
            return 'تم تعديل ملفات لكن لم تتحقق قراءة المخرجات أو اختبارات ناجحة لكل التعديلات.'
        if asked_for_tests and not self.tested:
            return 'طلب المستخدم إجراء اختبارات، ولم يتم تشغيل اختبار حتى الآن.'
        if self.tested and not all(self.test_results.values()):
            return 'نُفذت أوامر اختبار ولكن لم يُؤكد اجتياز أي منها.'
        return ''

    def evidence_text(self) -> str:
        parts=[]
        if self.available_files:
            parts.append('مسارات موجودة (اختر منها ولا تخمّن): '+', '.join(self.available_files[:45]))
        if self.reads: parts.append('ملفات طُلبت قراءتها: '+', '.join(self.reads.keys()))
        if self.kind == 'review':
            remaining = [p for p in self.review_targets() if p not in self.reads]
            if remaining: parts.append('المطلوب قراءته تالياً، من الفهرس الحقيقي: '+', '.join(remaining[:5]))
            incomplete = [p for p in self.reads if p not in self.read_complete]
            if incomplete: parts.append('ملفات لم تُقرأ بالكامل ويجب التصريح بذلك: '+', '.join(incomplete[:6]))
            full, partial,total = self.review_progress()
            parts.append(f'تغطية الأسطر المؤكدة: {full}/{total} ملفات كاملة، {partial} ملفات جزئية.')
            next_target = self.next_review_read()
            if next_target: parts.append(f'استكمل القراءة من: {next_target[0]} start_line={next_target[1]}')
        if self.writes: parts.append('ملفات عُدلت: '+', '.join(self.writes))
        if self.skill_findings:parts.append('ملاحظات الاختصاصات الأخيرة (تحتاج تحققًا): '+json.dumps(self.skill_findings[-3:],ensure_ascii=False)[:1000])
        if self.tested: parts.append('أوامر فحص نُفذت: '+', '.join(self.tested[-4:]))
        if self.archives: parts.append('ملفات ZIP أُنشئت: '+', '.join(self.archives))
        if self.errors: parts.append('أخطاء أدوات: '+' | '.join(self.errors[-3:]))
        return '\n'.join(parts)[:3500]

    def report(self) -> str:
        lines=[f'المهمة: {self.kind} | استدعاءات أدوات تراكمية: {self.tools_run}',
               f'ملفات قُرئت: {len(self.reads)} | ملفات عُدلت: {len(self.writes)} | اختبارات ناجحة: {len(self.test_ok)} | ZIP: {len(self.archives)}']
        if self.reads:lines.append('الفحص: '+', '.join(self.reads.keys())[:1000])
        if self.kind == 'review':
            required = self.review_targets()
            full,part,total=self.review_progress()
            lines.append(f'الفهرس: {self.discovered_count} ملفًا مكتشفًا، {len(required)} هدفًا نصيًا، {max(0,len(self.available_files)-len(required))} غير نصي؛ مستثنى: {self.excluded_files!s}'[:1200])
            lines.append(f'تغطية موثقة: {full}/{total} ملفاً كاملاً، {part} ملفاً جزئياً، {total-full-part} لم يُقرأ')
        if self.writes:lines.append('التعديلات: '+', '.join(self.writes[:25]))
        if self.kind == 'review':
            pending = [p for p in self.review_targets() if p not in self.reads]
            if pending: lines.append('لم تُقرأ بعد: '+', '.join(pending[:30]))
            partial = [p for p in self.reads if p not in self.read_complete]
            if partial: lines.append('مقاطع فقط (ليست قراءة كاملة): '+', '.join(
                f'{p} ({self.reads[p]}/{self.read_totals.get(p,"?")} سطر)' for p in partial[:30]))
            if self.read_complete: lines.append('قُرئت بالكامل: '+', '.join(self.read_complete[:30]))
        if self.skill_findings:lines.append(f'تحليلات الأدوار المتخصصة المسجلة: {len(self.skill_findings)} (مخرجات نموذج غير مثبتة كاختبارات)')
        if self.errors:lines.append('آخر خطأ: '+self.errors[-1])
        return '\n'.join(lines)

    def progress_payload(self):
        full,partial,total=self.review_progress()
        targets=self.review_targets()
        def covered(path):
            ranges=self.delivered_ranges.get(path,[])
            return bool(ranges and ranges[0][0]==1 and ranges[0][1]>=self.read_totals.get(path,1))
        files=[{'path':p,'status':'مقروء بالكامل' if p in self.read_complete else 'جزئي' if p in self.reads else 'غير مقروء',
                'total':self.read_totals.get(p),'ranges':self.read_ranges.get(p,[]),
                'delivered':covered(p),'reason':'سطر مقتطع' if p in self.read_truncated_lines else ''} for p in targets]
        files.extend({'path':p,'status':'مستبعد','reason':'نوع غير نصي/غير مدعوم'} for p in self.available_files if p not in targets)
        return {'counts':{'targeted':total,'full':full,'partial':partial,'unread':total-full-partial},
                'files':files,'tests':[{'command':k,'ok':v} for k,v in self.test_results.items()],
                'discovered_count':self.discovered_count,'excluded':self.excluded_files,
                'inventory_truncated':self.inventory_truncated}

    def snapshot(self) -> dict:
        return {'schema':2,'targets':self.review_targets(),'failed_calls':self.failed_calls,'read_hashes':self.read_hashes,'delivered_ranges':self.delivered_ranges,'discovered_count':self.discovered_count,'inventory_truncated':self.inventory_truncated,'excluded_files':self.excluded_files,'successful_tools':self.successful_tools,'failed_tools':self.failed_tools,'test_results':self.test_results,'skill_findings':self.skill_findings,'request':self.request, 'workspace':self.workspace, 'kind':self.kind,
                'reads':self.reads, 'read_complete': self.read_complete, 'read_ranges':self.read_ranges, 'read_totals':self.read_totals, 'read_truncated_lines':self.read_truncated_lines, 'writes':self.writes[-100:],
                'verified':self.verified[-100:], 'tested':self.tested[-60:], 'test_ok':self.test_ok[-60:],
                'archives':self.archives[-40:], 'errors':self.errors[-12:],
                'available_files':self.available_files, 'tools_run':self.tools_run}
