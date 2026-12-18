"""Arabic RTL browser UI for the local Windows Ollama agent.

Uses Python's standard-library HTTP server. It binds only to 127.0.0.1,
requires a random per-launch token for every write request and never exposes
user files or directories as HTTP routes. The browser is only a presentation
layer; all tool approvals still pass through agent_core/agent_tools.
"""
from __future__ import annotations

import json
import hashlib
import http.client
import os
import sqlite3
import tempfile
import uuid
import math
import queue
import secrets
import sys
import threading
import time
import webbrowser
import urllib.request
import urllib.error
import zipfile
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, quote
from workspace_files import (files_list, files_children, list_project_imports, safe_target,
    import_upload, download_path, zip_export, MAX_UPLOAD)

from agent_core import LocalAgent
from chat_store import ChatStore
from voice_engine import SpeechTranscriber, MAX_AUDIO, SUPPORTED_AUDIO
from voice_setup import WhisperSetup

from instance_lock import InstanceLock, LockBusyError
from version import DISPLAY_VERSION
from paths import APP_DATA, RESOURCE_ROOT, APP_ROOT

ROOT = RESOURCE_ROOT
WEB = ROOT / 'webui'
CONFIG = APP_DATA / 'config.json'
DEFAULT_WORKSPACE = Path.home() / 'SmartAgent_Workspace'
VERSION = DISPLAY_VERSION


def load_config() -> dict:
    try:
        data = json.loads(CONFIG.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


class AgentSession:
    """Single local Ollama worker, multiple independent durable conversations."""
    def __init__(self, config_file: Path = CONFIG, agent_factory=LocalAgent):
        self.config_file = Path(config_file)
        self.agent_factory = agent_factory
        self.lock = threading.RLock()
        self.token = secrets.token_urlsafe(32)
        self.worker = None
        self.transcriber = SpeechTranscriber(self.config_file.parent / 'voice_models')
        self.voice_setup = WhisperSetup(self.config_file.parent / 'voice_models')
        self.voice_setup.maintenance_lock = self.transcriber.lock
        self._voice_cache = None
        self._voice_cache_at = 0.0
        self._voice_cache_lock = threading.Lock()
        self.busy_task_id = None
        self.stop_event = threading.Event()
        self.pending: dict[str, dict] = {}
        self.busy = False
        self.busy_chat_id: str | None = None
        self.config = load_config() if config_file == CONFIG else self._read_config_file()
        self.store = ChatStore(self.config_file.parent / 'data' / 'smartagent_chats.sqlite3')
        existing = self.store.list_chats()
        self.default_chat_id = existing[0]['id'] if existing else self.store.create_chat()['id']
        if not existing:
            self.add_event('status', 'المحادثة جاهزة. يمكنك إنشاء محادثات متعددة وحفظها محلياً.', chat_id=self.default_chat_id)

    def _read_config_file(self) -> dict:
        try:
            data = json.loads(self.config_file.read_text(encoding='utf-8'))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_config(self, config: dict):
        # Atomically replace the preference file; project selection is authoritative in SQLite.
        self.config_file.parent.mkdir(parents=True,exist_ok=True)
        fd,tempname=tempfile.mkstemp(prefix='.config-',dir=self.config_file.parent)
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as stream:
                json.dump(config,stream,ensure_ascii=False,indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tempname,self.config_file)
        finally:
            Path(tempname).unlink(missing_ok=True)
        self.config=config

    def voice_status(self):
        with self._voice_cache_lock:
            now=time.monotonic()
            if (self._voice_cache is None or now-self._voice_cache_at>3
                    or bool(getattr(self.voice_setup,'busy',False)) != bool(self._voice_cache.get('busy'))):
                self._voice_cache=self.voice_setup.status()
                self._voice_cache_at=now
            return self._voice_cache

    def _resolve_chat(self, chat_id: str | None) -> str:
        resolved = chat_id or self.default_chat_id
        if not self.store.get_chat(resolved):
            raise ValueError('المحادثة غير موجودة أو حُذفت.')
        return resolved

    def create_chat(self, title: str = 'محادثة جديدة') -> dict:
        with self.lock:
            chat = self.store.create_chat(str(title).strip()[:80] or 'محادثة جديدة')
            # Do not silently bind every new chat to the last imported subproject.
            library = self.project_library_for_chat(self.default_chat_id)
            self.store.update_workspace(chat['id'], str(library))
            chat = self.store.get_chat(chat['id'])
            self.default_chat_id = chat['id']
            return chat

    def rename_chat(self, chat_id: str, title: str) -> dict:
        with self.lock:
            return self.store.rename_chat(self._resolve_chat(chat_id), title)

    def delete_chat(self, chat_id: str) -> dict:
        with self.lock:
            chat_id = self._resolve_chat(chat_id)
            if self.busy and chat_id == self.busy_chat_id:
                raise RuntimeError('أوقف مهمة هذه المحادثة وانتظر انتهاءها قبل حذفها.')
            self.store.delete_chat(chat_id)
            remaining = self.store.list_chats()
            if not remaining:
                remaining = [self.store.create_chat()]
            if self.default_chat_id == chat_id:
                self.default_chat_id = remaining[0]['id']
            return {'deleted': True, 'selected_chat_id': self.default_chat_id}

    def add_event(self, kind: str, message: str, chat_id: str | None = None, **extra) -> int:
        with self.lock:
            cid = self._resolve_chat(chat_id)
            return self.store.append(cid, kind, message, extra)

    @staticmethod
    def _checkpoint_progress(checkpoint):
        if not checkpoint or checkpoint.get('kind')!='review':
            return None
        targets=checkpoint.get('targets',[])
        if not targets:
            from workflow_engine import WorkJournal
            # Build a target list using inventory only, not filesystem reads.
            journal=WorkJournal(checkpoint.get('request',''),Path(checkpoint.get('workspace') or '.'))
            journal.available_files=checkpoint.get('available_files',[])
            targets=journal.review_targets()
        reads=checkpoint.get('reads',{})
        complete=set(checkpoint.get('read_complete',[]))
        totals=checkpoint.get('read_totals',{})
        files=[]
        for path in targets:
            files.append({'path':path,'total':totals.get(path),'status':
                'مقروء بالكامل' if path in complete else 'جزئي' if path in reads else 'لم يُقرأ'})
        files.extend({'path':str(path),'status':'مستبعد','reason':'خارج نطاق القراءة الآلية'}
                     for path in checkpoint.get('excluded_files',[]))
        full=sum(p in complete for p in targets)
        partial=sum(p in reads and p not in complete for p in targets)
        return {'counts':{'targeted':len(targets),'full':full,'partial':partial,'unread':len(targets)-full-partial},
                'files':files,'tests':checkpoint.get('tested',[])}

    def get_state(self, after: int = 0, chat_id: str | None = None) -> dict:
        voice = self.voice_status()
        with self.lock:
            cid = self._resolve_chat(chat_id)
            chat = self.store.get_chat(cid)
            events=self.store.get_events(cid,after)
            latest=self.store.latest_id(cid)
            checkpoint=self.store.get_checkpoint(cid)
            return {
                'version': VERSION, 'busy': self.busy,
                'busy_chat_id': self.busy_chat_id,
                'task_id': self.busy_task_id,
                'stop_requested': self.busy and self.stop_event.is_set(),
                'pending_approval_chat_ids': sorted({v['chat_id'] for v in self.pending.values() if not v['event'].is_set()}),
                'chat_id': cid,
                'chat': chat,
                'pending_approval_ids': [key for key, val in self.pending.items()
                                         if val['chat_id'] == cid and not val['event'].is_set()],
                'chats': self.store.list_chats(),
                'config': {
                    'model': self.config.get('model', 'qwen3.5:9b-q4_K_M'),
                    'ollama_url': self.config.get('ollama_url', 'http://127.0.0.1:11434'),
                    'workspace': chat['workspace'] or self.config.get('workspace', str(DEFAULT_WORKSPACE)),
                    'max_steps': self.config.get('max_steps', 40),
                    'auto_continue': self.config.get('auto_continue', True),
                },
                'events': events,
                'checkpoint': bool(checkpoint),
                'latest_id': latest,
                'has_more': bool(after and events and events[-1]['id']<latest),
                'review_progress':self._checkpoint_progress(checkpoint),
                'voice': {'browser': True, 'offline_available': voice['models']},
            }

    def workspace_for_chat(self, chat_id: str | None, revision=None) -> Path:
        with self.lock:
            chat = self.store.get_chat(self._resolve_chat(chat_id))
            if revision is not None and int(revision)!=chat['workspace_revision']:
                raise RuntimeError('تغير مسار المحادثة. حدّث الصفحة وحاول مجددا.')
            root = Path(chat['workspace'] or self.config.get('workspace', str(DEFAULT_WORKSPACE))).expanduser().resolve()
        return self._validated_workspace(str(root))

    @staticmethod
    def _validated_workspace(value):
        if not isinstance(value,str) or not value.strip() or len(value)>1000:
            raise ValueError('حدد مساراً صالحاً لمجلد المشروع.')
        root=Path(value.strip()).expanduser().resolve()
        if root.anchor==str(root) or root==Path.home().resolve():
            raise ValueError('اختر مجلد مشروع محدداً، وليس القرص أو مجلد المستخدم الرئيسي.')
        root.mkdir(parents=True,exist_ok=True)
        if not root.is_dir(): raise ValueError('مسار المشروع ليس مجلداً.')
        return root

    def set_workspace(self, chat_id: str | None, value: str, revision=None) -> dict:
        with self.lock:
            cid=self._resolve_chat(chat_id)
            if self.busy and self.busy_chat_id==cid:
                raise RuntimeError('أوقف مهمة المحادثة قبل تغيير المشروع.')
            if revision is not None and int(revision)!=self.store.get_chat(cid)['workspace_revision']:
                raise RuntimeError('تغير مسار المحادثة. حدّث الصفحة وحاول مجددا.')
            root=self._validated_workspace(value)
            new_revision=self.store.update_workspace(cid,str(root),int(revision) if revision is not None else None)
            return {'ok':True,'workspace':str(root),'workspace_revision':new_revision}

    def project_library_for_chat(self, chat_id: str | None) -> Path:
        """Imported projects remain in one library even when a subproject is active."""
        current = self.workspace_for_chat(chat_id)
        # Prefer the chat's actual workspace. A globally saved library must not
        # steal uploads from another conversation's independent workspace.
        for parent in (current, *current.parents):
            if parent.name == 'projects':
                return parent.parent
        with self.lock:
            saved = self.config.get('project_library_workspace', '')
        if saved:
            library = Path(saved).expanduser().resolve()
            if library.is_dir() and (current == library or current.is_relative_to(library / 'projects')):
                return library
        return current

    def note_project_library(self, workspace: Path):
        with self.lock:
            saved = dict(self.config)
            saved['project_library_workspace'] = str(Path(workspace).resolve())
            self._save_config(saved)

    def select_imported_project(self, chat_id: str | None, project_path: str, revision=None) -> dict:
        """Only select a real imported subdirectory, not arbitrary filesystem paths."""
        path = str(project_path).replace('\\','/')
        if not path.startswith('projects/') or len(path)>900:
            raise ValueError('اختر مشروعاً من مجلد projects المستورد فقط.')
        with self.lock:
            cid=self._resolve_chat(chat_id)
            self.workspace_for_chat(cid,revision)
            root = self.project_library_for_chat(cid)
            chosen = safe_target(root,path)
            allowed = safe_target(root,'projects')
            if not chosen.is_relative_to(allowed) or not chosen.is_dir() or chosen.is_symlink():
                raise ValueError('المشروع المحدد غير موجود أو غير مسموح.')
            result=self.set_workspace(cid,str(chosen),revision)
        result['project_name']=chosen.name
        return result

    def start_task(self, values: dict) -> dict:
        prompt = str(values.get('message') or '').strip()
        if not prompt:
            raise ValueError('اكتب رسالة أو مهمة قبل الإرسال.')
        if len(prompt) > 120_000:
            raise ValueError('الرسالة طويلة جداً.')
        endpoint = str(values.get('ollama_url') or '').strip().rstrip('/')
        if endpoint not in ('http://127.0.0.1:11434', 'http://localhost:11434'):
            raise ValueError('يُسمح فقط بخادم Ollama المحلي http://127.0.0.1:11434.')
        model = str(values.get('model') or '').strip()
        if not model or len(model) > 160:
            raise ValueError('حدد اسم النموذج في الإعدادات.')
        workspace_value = str(values.get('workspace') or '').strip()
        if not workspace_value:
            raise ValueError('حدد مسار مجلد المشروع في الإعدادات.')
        task_id=uuid.uuid4().hex
        revision=values.get('workspace_revision')
        try:
            max_steps = max(1, min(int(values.get('max_steps') or 30), 60))
        except (ValueError, TypeError) as exc:
            raise ValueError('عدد الخطوات غير صالح.') from exc

        auto_continue = values.get('auto_continue', self.config.get('auto_continue', True)) is True
        with self.lock:
            chat_id = self._resolve_chat(values.get('chat_id'))
            if self.busy:
                raise RuntimeError('هناك مهمة قيد التنفيذ في محادثة أخرى أو في هذه المحادثة. يمكنك قراءة المحادثات حتى تنتهي.')
            # Check the submitted conversation snapshot, then resolve once.
            if revision is not None and int(revision)!=self.store.get_chat(chat_id)['workspace_revision']:
                raise RuntimeError('تغير مسار المحادثة. حدّث الصفحة قبل الإرسال.')
            workspace=self._validated_workspace(workspace_value)
            saved=dict(self.config)
            saved.update({'model':model,'ollama_url':endpoint,'max_steps':max_steps,'auto_continue':auto_continue})
            self._save_config(saved)
            resume_requested=prompt.lower().startswith(('تابع المهمة','أكمل المهمة السابقة','اكمل المهمة السابقة','استكمل المهمة','continue task','resume task'))
            checkpoint=self.store.get_checkpoint(chat_id) if resume_requested else None
            if checkpoint and checkpoint.get('workspace')!=str(workspace):
                checkpoint=None
            history=self.store.previous_dialogue(chat_id)
            new_revision,latest=self.store.begin_task(chat_id,str(workspace),prompt,task_id,bool(checkpoint),int(revision) if revision is not None else None)
            self.stop_event=threading.Event()
            self.busy=True
            self.busy_chat_id=chat_id
            self.busy_task_id=task_id
            stop_event=self.stop_event
            latest_review_progress=None

            def notify(kind: str, message: str):
                nonlocal latest_review_progress
                if kind=='review_progress':
                    # Intermediate snapshots are already durable in the checkpoint;
                    # avoid storing an entire inventory again at every step.
                    latest_review_progress=message
                    return
                if kind == 'checkpoint':
                    if message:
                        try:
                            payload=json.loads(message)
                            if payload.get('workspace')!=str(workspace):
                                raise ValueError('تعارض نطاق نقطة الاستئناف.')
                            payload['task_id']=task_id
                            payload['workspace_revision']=new_revision
                            self.store.save_checkpoint(chat_id,payload)
                        except (ValueError,TypeError) as exc:
                            self.add_event('warning','تعذر حفظ نقطة الاستئناف: '+str(exc)[:120],chat_id=chat_id)
                    else:
                        self.store.clear_checkpoint(chat_id)
                    return
                self.add_event(kind, message, chat_id=chat_id, task_id=task_id)

            def approve(tool: str, details: str) -> bool:
                details=str(details)
                # Never approve a truncated request.
                if len(details.encode('utf-8'))>1024*1024:
                    return False
                fingerprint=hashlib.sha256((str(tool)+'\0'+details).encode()).hexdigest()
                approval_id = secrets.token_urlsafe(12)
                gate = threading.Event()
                with self.lock:
                    self.pending[approval_id] = {'event':gate,'approved':False,'chat_id':chat_id,'task_id':task_id,'details_hash':fingerprint}
                    self.add_event('approval', 'مطلوب إذنك قبل تنفيذ الأداة', chat_id=chat_id,
                                   approval_id=approval_id, tool=str(tool), details=details, details_hash=fingerprint, task_id=task_id)
                deadline=time.monotonic()+120
                while not gate.wait(0.15):
                    if stop_event.is_set() or time.monotonic()>=deadline:
                        break
                with self.lock:
                    request = self.pending.pop(approval_id, None)
                    return bool(request and request['approved'] and not stop_event.is_set() and time.monotonic()<deadline)

            def runner():
                outcome = 'unknown'
                try:
                    # User-visible rounds, maximum three. Never continue silently
                    # forever or repeat a round without new verified evidence.
                    max_rounds = min(3, max(1, math.ceil(60 / max_steps))) if auto_continue else 1
                    previous_marker = None
                    for round_no in range(max_rounds):
                        if stop_event.is_set(): break
                        if round_no:
                            self.add_event('progress', f'استمرار تلقائي: الجولة {round_no+1}/{max_rounds}',chat_id=chat_id)
                        step_budget=min(max_steps, 60 - round_no * max_steps)
                        agent = self.agent_factory(workspace, model, endpoint, notify, approve, stop_event, step_budget)
                        agent.prior_messages = history
                        snapshot = self.store.get_checkpoint(chat_id) if round_no else checkpoint
                        if snapshot:
                            agent.resume_context = snapshot
                        next_prompt = prompt if round_no == 0 else 'تابع المهمة السابقة من حيث توقفت، وأكمل ما لم يُنجز وفق الأدلة السابقة.'
                        agent.execute_task(next_prompt)
                        outcome = getattr(agent, 'last_outcome', 'completed')
                        if outcome != 'partial' or not auto_continue: break
                        updated = self.store.get_checkpoint(chat_id)
                        if not updated: break
                        # Include actual read cursors, not just number of files.
                        # Reading lines 1-40 then 41-80 is real progress.
                        marker = (tuple(sorted(updated.get('reads',{}).items())),
                                  tuple(updated.get('read_complete',[])),
                                  len(updated.get('writes',[])), len(updated.get('tested',[])),
                                  len(updated.get('archives',[])))
                        if marker == previous_marker:
                            self.add_event('warning','لم تظهر أدلة تقدم جديدة؛ أوقفت الاستمرار التلقائي لمنع التكرار.',chat_id=chat_id)
                            break
                        previous_marker = marker
                except Exception as exc:
                    outcome = 'failed'
                    self.add_event('error', f'تعذر تنفيذ المهمة: {type(exc).__name__}: {exc}', chat_id=chat_id)
                finally:
                    if stop_event.is_set():
                        outcome = 'stopped'
                    with self.lock:
                        self.busy = False
                        self.busy_chat_id = None
                        self.busy_task_id = None
                        for p in self.pending.values():
                            p['event'].set()
                        self.pending.clear()
                        status_text = {
                            'completed':'انتهت الجولة. راجع نتيجة الأدوات للتأكد من تحقق الطلب.',
                            'partial':'توقفت الجولة عند حد الخطوات، وقد تبقت أجزاء من المهمة.',
                            'failed':'تعذر إتمام المهمة. راجع رسالة الخطأ في المحادثة والسجل.',
                            'stopped':'أوقفت المهمة بناءً على طلبك.',
                        }.get(outcome, 'انتهت الجولة. راجع سجل التنفيذ.')
                        if latest_review_progress:
                            self.add_event('review_progress',latest_review_progress,chat_id=chat_id,task_id=task_id)
                        self.store.end_task(chat_id,task_id,outcome,status_text)

            self.worker = threading.Thread(target=runner, daemon=True, name='SmartAgent-worker')
            try:
                self.worker.start()
            except BaseException:
                self.busy=False
                self.busy_chat_id=None
                self.busy_task_id=None
                self.worker=None
                self.store.end_task(chat_id,task_id,'failed','تعذر بدء عامل التنفيذ.')
                raise
            return {'accepted':True,'chat_id':chat_id,'task_id':task_id,'workspace':str(workspace),
                    'workspace_revision':new_revision,'latest_id':latest}

    def health(self, model=None, endpoint=None) -> dict:
        endpoint=(endpoint or self.config.get('ollama_url','http://127.0.0.1:11434')).rstrip('/')
        model=model or self.config.get('model','qwen3.5:9b-q4_K_M')
        if endpoint not in ('http://127.0.0.1:11434', 'http://localhost:11434'):
            return {'ok': False, 'message': 'عنوان Ollama خارج الخادم المحلي المعتمد.'}
        try:
            # No redirects, proxies, DNS or outbound fallback from this local health check.
            conn=http.client.HTTPConnection('127.0.0.1',11434,timeout=3)
            try:
                conn.request('GET','/api/tags')
                response=conn.getresponse()
                if response.status!=200:
                    raise ValueError('Ollama HTTP '+str(response.status))
                raw=response.read(2*1024*1024+1)
                if len(raw)>2*1024*1024:
                    raise ValueError('حجم استجابة Ollama كبير جداً.')
                data=json.loads(raw)
            finally:
                conn.close()
            available = [v.get('name', '') for v in data.get('models', [])]
            found = model in available
            return {'ok': True, 'model_found': found, 'configured_model': model,
                    'models': available[:40],
                    'message': 'Ollama متصل.' if found else 'Ollama متصل، لكن النموذج المحدد غير موجود ضمن النماذج المثبتة.'}
        except (OSError, ValueError, http.client.HTTPException) as exc:
            return {'ok': False, 'message': 'تعذر الاتصال بـ Ollama: ' + str(exc)[:160]}

    def answer_approval(self, approval_id: str, approved: bool, chat_id: str | None = None, details_hash=None) -> None:
        with self.lock:
            request = self.pending.get(approval_id)
            if not request:
                raise ValueError('انتهت صلاحية الموافقة أو تمت الإجابة بالفعل.')
            if chat_id and chat_id != request['chat_id']:
                raise ValueError('طلب الموافقة يخص محادثة أخرى.')
            if request['event'].is_set():
                raise ValueError('تمت معالجة طلب الموافقة.')
            if details_hash is not None and not secrets.compare_digest(str(details_hash),request['details_hash']):
                raise ValueError('تغيرت تفاصيل طلب الموافقة.')
            request['approved'] = bool(approved)
            request['event'].set()
            self.add_event('status', 'تم السماح بالأداة لهذه المرة.' if approved else 'تم رفض تنفيذ الأداة.',
                           chat_id=request['chat_id'])

    def stop(self, chat_id: str | None = None) -> None:
        with self.lock:
            if not self.busy:
                return
            if chat_id and chat_id != self.busy_chat_id:
                raise ValueError('المهمة الجاري تنفيذها تخص محادثة أخرى.')
            self.stop_event.set()
            for request in self.pending.values():
                request['event'].set()
            self.add_event('warning', 'طلبت إيقاف المهمة، سيُوقف الوكيل أقرب فرصة متاحة.', chat_id=self.busy_chat_id)


class SmartHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_handler(session: AgentSession):
    class Handler(BaseHTTPRequestHandler):
        server_version = 'SmartAgent/'+VERSION.lstrip('v')

        def log_message(self, format, *args):
            # Don't dump task messages or approval arguments into console logs.
            if self.command != 'GET' or self.path.split('?')[0] != '/api/state':
                super().log_message(format, *args)

        def _json(self, obj, status: int = 200):
            data = json.dumps(obj, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _send_asset(self, name: str, mime: str):
            data = (WEB / name).read_bytes()
            if name=='index.html':
                data=data.replace(b'{{SMARTAGENT_VERSION}}',VERSION.encode())
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', "default-src 'self'; connect-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; form-action 'self'; base-uri 'none'")
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _stream_download(self, stream, name: str, size: int, mime: str):
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(size))
            self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + quote(name, safe=''))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'none'; sandbox")
            self.end_headers()
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk: break
                self.wfile.write(chunk)

        def _send_file(self, target: Path):
            with target.open('rb') as source:
                return self._stream_download(source, target.name, target.stat().st_size, 'application/octet-stream')

        def _host_ok(self):
            host = self.headers.get('Host', '')
            port = self.server.server_address[1]
            return host in (f'127.0.0.1:{port}', f'localhost:{port}')

        def do_GET(self):
            if not self._host_ok():
                return self._json({'error': 'العنوان غير مسموح.'}, 403)
            route = urlsplit(self.path)
            if route.path == '/':
                return self._send_asset('index.html', 'text/html; charset=utf-8')
            if route.path == '/style.css':
                return self._send_asset('style.css', 'text/css; charset=utf-8')
            if route.path == '/app.js':
                return self._send_asset('app.js', 'application/javascript; charset=utf-8')
            if route.path.startswith('/api/') and not secrets.compare_digest(self.headers.get('X-SmartAgent-Token',''),session.token):
                return self._json({'error':'انتهت الجلسة، افتح البرنامج من المشغّل مجدداً.'},403)
            if route.path in ('/api/files', '/api/files/browse', '/api/files/projects', '/api/files/download', '/api/files/export'):
                if not secrets.compare_digest(self.headers.get('X-SmartAgent-Token', ''), session.token):
                    return self._json({'error':'لم يتم قبول تصريح هذه الجلسة.'}, 403)
                args = parse_qs(route.query)
                try:
                    with session.lock:
                        cid=session._resolve_chat(args.get('chat_id',[None])[0])
                        root=session.workspace_for_chat(cid,args.get('workspace_revision',[None])[0])
                        library=session.project_library_for_chat(cid) if route.path=='/api/files/projects' else None
                    if route.path == '/api/files':
                        return self._json(files_list(root))
                    if route.path == '/api/files/browse':
                        return self._json(files_children(root, args.get('path',[''])[0]))
                    if route.path == '/api/files/projects':
                        data=list_project_imports(library)
                        data['active_workspace']=str(root)
                        return self._json(data)
                    rel = args.get('path', [''])[0]
                    if route.path == '/api/files/download':
                        return self._send_file(download_path(root, rel))
                    handle, name, size = zip_export(root, rel)
                    try:
                        return self._stream_download(handle, name, size, 'application/zip')
                    finally:
                        handle.close()
                except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as exc:
                    return self._json({'error':str(exc)}, 400)
            if route.path == '/api/health':
                args=parse_qs(route.query)
                return self._json(session.health(args.get('model',[None])[0],args.get('ollama_url',[None])[0]))
            if route.path == '/api/voice/status':
                return self._json(session.voice_status())
            if route.path == '/api/state':
                try:
                    after = max(0, int(parse_qs(route.query).get('after', [0])[0]))
                except (ValueError, TypeError):
                    after = 0
                try:
                    return self._json(session.get_state(after, parse_qs(route.query).get('chat_id', [None])[0]))
                except sqlite3.Error:
                    return self._json({'error':'تعذر قراءة المحادثات مؤقتاً.'},503)
                except ValueError as exc:
                    return self._json({'error': str(exc)}, 404)
            return self._json({'error': 'غير موجود'}, 404)

        def do_POST(self):
            if not self._host_ok():
                return self._json({'error': 'العنوان غير مسموح.'}, 403)
            origin = self.headers.get('Origin')
            port = self.server.server_address[1]
            if origin and origin not in (f'http://127.0.0.1:{port}', f'http://localhost:{port}'):
                return self._json({'error': 'مصدر الطلب غير مسموح.'}, 403)
            if not secrets.compare_digest(self.headers.get('X-SmartAgent-Token', ''), session.token):
                return self._json({'error': 'لم يتم قبول تصريح هذه الجلسة.'}, 403)
            route = urlsplit(self.path).path
            if route == '/api/files/upload':
                args = parse_qs(urlsplit(self.path).query)
                name = args.get('name', [''])[0]
                chat_id = args.get('chat_id', [None])[0]
                extract = args.get('extract', ['0'])[0] == '1'
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if not (0 < length <= MAX_UPLOAD):
                        raise ValueError('الحد الأقصى لرفع الملف 100 ميجابايت.')
                    if self.headers.get('Content-Type','').split(';')[0].strip().lower() != 'application/octet-stream':
                        return self._json({'error':'صيغة الرفع غير صحيحة.'},415)
                    with session.lock:
                        cid=session._resolve_chat(chat_id)
                        if session.busy and session.busy_chat_id==cid:
                            raise RuntimeError('انتظر انتهاء المهمة قبل رفع الملفات إلى مشروعها.')
                        root=session.workspace_for_chat(cid,args.get('workspace_revision',[None])[0])
                        if extract: root=session.project_library_for_chat(cid)
                    result = import_upload(root, self.rfile, length, name, extract)
                    if extract:
                        session.note_project_library(root)
                        result['library_workspace']=str(root)
                    return self._json(result,201)
                except (OSError, ValueError, zipfile.BadZipFile, RuntimeError) as exc:
                    return self._json({'error':str(exc)},400)
            if route == '/api/transcribe':
                mime = self.headers.get('Content-Type', '').split(';')[0].strip().lower()
                if mime not in SUPPORTED_AUDIO:
                    return self._json({'error': 'صيغة التسجيل غير مدعومة.'}, 415)
                try:
                    size = int(self.headers.get('Content-Length', '0'))
                    if not (500 < size <= MAX_AUDIO):
                        raise ValueError('حجم الصوت غير صالح (الحد الأقصى 8MB).')
                    model_name = self.headers.get('X-Voice-Model', 'base')
                    if session.voice_setup.busy: raise RuntimeError('انتظر انتهاء تجهيز الصوت.')
                    language=self.headers.get('X-Voice-Language','ar')
                    audio=self.rfile.read(size)
                    if language=='ar':
                        result=session.transcriber.transcribe(audio,mime,model_name)
                    else:
                        result=session.transcriber.transcribe(audio,mime,model_name,language)
                    return self._json(result)
                except (OSError, ValueError, RuntimeError) as exc:
                    return self._json({'error': str(exc)}, 400)
            if self.headers.get('Content-Type', '').split(';')[0].strip().lower() != 'application/json':
                return self._json({'error': 'صيغة الطلب غير مسموحة.'}, 415)
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if size <= 0 or size > 250_000:
                    raise ValueError('حجم الطلب غير صالح.')
                payload = json.loads(self.rfile.read(size))
                if not isinstance(payload, dict):
                    raise ValueError('يجب أن يحتوي الطلب على بيانات.')
                route = urlsplit(self.path).path
                if route == '/api/voice/install':
                    result=session.voice_setup.start(str(payload.get('model') or 'base'))
                    session._voice_cache=None
                    return self._json(result,202)
                if route == '/api/files/select_project':
                    return self._json(session.select_imported_project(payload.get('chat_id'),str(payload.get('project_path') or ''),payload.get('workspace_revision')))
                if route == '/api/files/workspace':
                    return self._json(session.set_workspace(payload.get('chat_id'),payload.get('workspace',''),payload.get('workspace_revision')))
                if route == '/api/chats/create':
                    return self._json(session.create_chat())
                if route == '/api/chats/rename':
                    return self._json(session.rename_chat(str(payload.get('chat_id','')), str(payload.get('title',''))))
                if route == '/api/chats/delete':
                    return self._json(session.delete_chat(str(payload.get('chat_id',''))))
                if route == '/api/start':
                    return self._json(session.start_task(payload))
                if route == '/api/approve':
                    session.answer_approval(str(payload.get('approval_id', '')), payload.get('approved') is True, str(payload.get('chat_id','')) or None,payload.get('details_hash'))
                    return self._json({'ok': True})
                if route == '/api/stop':
                    session.stop(str(payload.get('chat_id','')) or None)
                    return self._json({'ok': True})
                return self._json({'error': 'الطلب غير معروف.'}, 404)
            except sqlite3.Error:
                return self._json({'error':'تعذر حفظ بيانات المحادثة. أعد المحاولة لاحقاً.'},503)
            except RuntimeError as exc:
                return self._json({'error': str(exc)}, 409)
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                return self._json({'error': str(exc)}, 400)

    return Handler


def start_server(session: AgentSession | None = None, port: int = 8765):
    return SmartHTTPServer(('127.0.0.1',port),make_handler(session or AgentSession()))


def main():
    try:
        with InstanceLock(APP_DATA/'.smartagent.lock'):
            if (APP_ROOT/'.smartagent_update_transaction').exists():
                print('التحديث غير مكتمل. شغل برنامج التحديث لاستعادته أولاً.',file=sys.stderr)
                return 1
            session=AgentSession()
            session.store.mark_interrupted()
            server=start_server(session)
            url=f'http://127.0.0.1:{server.server_address[1]}/'
            print('SmartAgent '+VERSION,'Local interface:',url,flush=True)
            print('Keep this window open while using the agent.',flush=True)
            webbrowser.open(url+'#token='+session.token)
            try:
                server.serve_forever(poll_interval=0.2)
            except KeyboardInterrupt:
                session.stop()
                if session.worker:
                    session.worker.join()
            finally:
                server.server_close()
        return 0
    except (LockBusyError,OSError) as exc:
        print(str(exc),file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
