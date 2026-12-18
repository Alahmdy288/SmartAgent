"""Durable per-conversation history for SmartAgent (stdlib SQLite, no network)."""
from __future__ import annotations

import json
from contextlib import contextmanager
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


class ChatStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists() and self.path.stat().st_size:
            with self._db() as db:
                current=db.execute('PRAGMA user_version').fetchone()[0]
                if current>1:
                    raise RuntimeError('قاعدة البيانات من إصدار أحدث؛ لا يمكن تخفيض مخططها.')
                if current==0:
                    backup=self.path.with_name(self.path.name+'.pre-v1-'+uuid.uuid4().hex[:8]+'.bak')
                    self.backup_to(backup)
        with self._db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    workspace TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    type TEXT NOT NULL, text TEXT NOT NULL,
                    time TEXT NOT NULL, extra_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS idx_events_chat ON events(chat_id, id);
                CREATE TABLE IF NOT EXISTS task_checkpoints (
                    chat_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
            ''')
            # Apply additive migrations transactionally; existing rows remain valid.
            db.execute('BEGIN IMMEDIATE')
            cols = {r['name'] for r in db.execute('PRAGMA table_info(conversations)')}
            if 'workspace' not in cols:
                db.execute("ALTER TABLE conversations ADD COLUMN workspace TEXT NOT NULL DEFAULT ''")
            if 'workspace_revision' not in cols:
                db.execute('ALTER TABLE conversations ADD COLUMN workspace_revision INTEGER NOT NULL DEFAULT 0')
            cols = {r['name'] for r in db.execute('PRAGMA table_info(events)')}
            if 'task_id' not in cols:
                db.execute("ALTER TABLE events ADD COLUMN task_id TEXT NOT NULL DEFAULT ''")
            db.execute('''CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                workspace TEXT NOT NULL, status TEXT NOT NULL, started_at TEXT NOT NULL,
                ended_at TEXT)''')
            db.execute('CREATE INDEX IF NOT EXISTS idx_tasks_chat ON tasks(chat_id, started_at)')
            db.execute('PRAGMA user_version=1')

    @contextmanager
    def _db(self):
        db = sqlite3.connect(str(self.path), timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _as_chat(row):
        return dict(row) if row else None

    def list_chats(self) -> list[dict]:
        with self._db() as db:
            rows = db.execute('SELECT * FROM conversations ORDER BY updated_at DESC, rowid DESC').fetchall()
            return [self._as_chat(r) for r in rows]

    def get_chat(self, chat_id: str) -> dict | None:
        with self._db() as db:
            return self._as_chat(db.execute('SELECT * FROM conversations WHERE id=?', (chat_id,)).fetchone())

    def create_chat(self, title: str = 'محادثة جديدة') -> dict:
        chat_id = uuid.uuid4().hex
        now = utc_now()
        with self._db() as db:
            db.execute('INSERT INTO conversations(id,title,created_at,updated_at) VALUES(?,?,?,?)',
                       (chat_id, title[:80], now, now))
        return self.get_chat(chat_id)

    def rename_chat(self, chat_id: str, title: str) -> dict:
        title = str(title).strip()
        if not title or len(title) > 80:
            raise ValueError('يجب أن يكون عنوان المحادثة بين 1 و80 حرفاً.')
        with self._db() as db:
            cur = db.execute('UPDATE conversations SET title=?,updated_at=? WHERE id=?',
                             (title, utc_now(), chat_id))
            if not cur.rowcount:
                raise ValueError('المحادثة غير موجودة.')
        return self.get_chat(chat_id)

    def delete_chat(self, chat_id: str) -> None:
        with self._db() as db:
            cur = db.execute('DELETE FROM conversations WHERE id=?', (chat_id,))
            if not cur.rowcount:
                raise ValueError('المحادثة غير موجودة.')

    @staticmethod
    def _set_workspace(db, chat_id, workspace, revision=None):
        row = db.execute('SELECT workspace, workspace_revision FROM conversations WHERE id=?', (chat_id,)).fetchone()
        if not row:
            raise ValueError('المحادثة غير موجودة.')
        if revision is not None and revision != row['workspace_revision']:
            raise RuntimeError('تغير المشروع منذ تحميل الصفحة. حدّث حالة المحادثة أولاً.')
        if row['workspace'] != workspace:
            db.execute('UPDATE conversations SET workspace=?,workspace_revision=workspace_revision+1,updated_at=? WHERE id=?',
                       (workspace, utc_now(), chat_id))
            db.execute('DELETE FROM task_checkpoints WHERE chat_id=?', (chat_id,))
            return row['workspace_revision'] + 1
        return row['workspace_revision']

    def update_workspace(self, chat_id: str, workspace: str, revision: int | None = None) -> int:
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            return self._set_workspace(db, chat_id, workspace, revision)

    @staticmethod
    def _insert_event(db, chat_id, kind, message, extra=None, task_id=''):
        extra = dict(extra or {})
        if task_id:
            extra['task_id'] = task_id
        cur = db.execute('INSERT INTO events(chat_id,type,text,time,extra_json,task_id) VALUES(?,?,?,?,?,?)',
                         (chat_id, kind, str(message), datetime.now().strftime('%H:%M:%S'),
                          json.dumps(extra, ensure_ascii=False), task_id))
        db.execute('UPDATE conversations SET updated_at=? WHERE id=?', (utc_now(), chat_id))
        return int(cur.lastrowid)

    def begin_task(self, chat_id, workspace, prompt, task_id, resume=False, revision=None):
        # Setup of the task, scope, cursor and messages is one durable transaction.
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            new_revision = self._set_workspace(db, chat_id, workspace, revision)
            if not resume:
                db.execute('DELETE FROM task_checkpoints WHERE chat_id=?', (chat_id,))
            row = db.execute('SELECT title FROM conversations WHERE id=?', (chat_id,)).fetchone()
            if row['title'] == 'محادثة جديدة' and not db.execute(
                    "SELECT 1 FROM events WHERE chat_id=? AND type='user' LIMIT 1", (chat_id,)).fetchone():
                db.execute('UPDATE conversations SET title=? WHERE id=?', (prompt.replace('\n',' ')[:60],chat_id))
            db.execute('INSERT INTO tasks(id,chat_id,workspace,status,started_at) VALUES(?,?,?,?,?)',
                       (task_id,chat_id,workspace,'running',utc_now()))
            self._insert_event(db,chat_id,'user',prompt,task_id=task_id)
            event_id=self._insert_event(db,chat_id,'status','بدأ تنفيذ المهمة في مساحة العمل: '+workspace,task_id=task_id)
            return new_revision, event_id

    def end_task(self, chat_id, task_id, outcome, status_text):
        with self._db() as db:
            db.execute('UPDATE tasks SET status=?,ended_at=? WHERE id=? AND chat_id=?',
                       (outcome,utc_now(),task_id,chat_id))
            self._insert_event(db,chat_id,'task_end',status_text,{'outcome':outcome},task_id)
            self._insert_event(db,chat_id,'finished',status_text,task_id=task_id)

    def mark_interrupted(self):
        with self._db() as db:
            rows=db.execute("SELECT id,chat_id FROM tasks WHERE status='running'").fetchall()
            for row in rows:
                db.execute("UPDATE tasks SET status='interrupted',ended_at=? WHERE id=?", (utc_now(),row['id']))
                self._insert_event(db,row['chat_id'],'task_end','انقطع التشغيل. استأنف المهمة إن كانت نقطة الاستئناف متوفرة.',
                                   {'outcome':'interrupted'},row['id'])

    def backup_to(self, destination: Path):
        destination=Path(destination)
        if destination.resolve() == self.path.resolve() or destination.exists():
            raise ValueError('اختر وجهة نسخة احتياطية جديدة.')
        with self._db() as source:
            with sqlite3.connect(str(destination)) as target:
                source.backup(target)
                if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise RuntimeError('فشل التحقق من النسخة الاحتياطية')

    def append(self, chat_id: str, kind: str, message: str, extra: dict | None = None) -> int:
        with self._db() as db:
            if not db.execute('SELECT 1 FROM conversations WHERE id=?', (chat_id,)).fetchone():
                raise ValueError('المحادثة غير موجودة.')
            return self._insert_event(db,chat_id,kind,message,extra,(extra or {}).get('task_id',''))

    def get_events(self, chat_id: str, after: int = 0, limit: int = 1200) -> list[dict]:
        with self._db() as db:
            # Initial load returns newest page; incremental requests never skip events.
            order = 'ASC' if after else 'DESC'
            rows = db.execute(f'SELECT id,type,text,time,extra_json FROM events WHERE chat_id=? AND id>? ORDER BY id {order} LIMIT ?', (chat_id, after, limit)).fetchall()
        events = []
        for r in (rows if after else reversed(rows)):
            item = {'id':r['id'], 'type':r['type'], 'text':r['text'], 'time':r['time']}
            try: item.update(json.loads(r['extra_json']))
            except (TypeError, ValueError): pass
            events.append(item)
        return events

    def latest_id(self, chat_id: str) -> int:
        with self._db() as db:
            row = db.execute('SELECT COALESCE(MAX(id),0) FROM events WHERE chat_id=?', (chat_id,)).fetchone()
            return int(row[0])

    def previous_dialogue(self, chat_id: str, limit: int = 12) -> list[dict]:
        """Recent *completed* user/answer messages only, never tool traces or approvals."""
        with self._db() as db:
            # Existing installations may have legacy events without a task_id.
            # Only retain legacy turns with their own explicit completed outcome.
            rows = db.execute("SELECT id,type,text,extra_json,task_id FROM events WHERE chat_id=? AND type IN ('user','answer','task_end') ORDER BY id DESC LIMIT 5000",
                              (chat_id,)).fetchall()
            completed = {r[0] for r in db.execute("SELECT id FROM tasks WHERE chat_id=? AND status='completed'",(chat_id,))}
        dialogue=[]
        legacy=[]
        for r in reversed(rows):
            kind=r['type']
            if r['task_id']:
                if r['task_id'] in completed and kind in ('user','answer'):
                    dialogue.append(r)
            elif kind=='user':
                legacy=[r]
            elif kind=='answer' and legacy:
                legacy.append(r)
            elif kind=='task_end':
                try:
                    if legacy and json.loads(r['extra_json']).get('outcome')=='completed':
                        dialogue.extend(legacy)
                except (TypeError,ValueError):
                    pass
                legacy=[]
        # A completed resumed task can have several interim answer events.
        # Keep the final answer only for each task.
        latest_answer={}
        for r in dialogue:
            if r['task_id'] and r['type']=='answer': latest_answer[r['task_id']]=r['id']
        dialogue=[r for r in dialogue if not r['task_id'] or r['type']!='answer' or latest_answer[r['task_id']]==r['id']]
        selected=dialogue[-limit:]
        result=[]
        budget=16000
        for r in reversed(selected):
            chunk=r['text'][:min(4000,budget)]
            if not chunk: break
            result.append({'role':'user' if r['type']=='user' else 'assistant','content':chunk})
            budget-=len(chunk)
        return list(reversed(result))

    def save_checkpoint(self, chat_id: str, payload: dict) -> None:
        """Resumable verified task facts, isolated per conversation."""
        if not self.get_chat(chat_id): raise ValueError('المحادثة غير موجودة.')
        data=json.dumps(payload,ensure_ascii=False)
        if not isinstance(payload, dict) or len(data.encode('utf-8'))>16 * 1024 * 1024:
            raise ValueError('بيانات الاستئناف كبيرة أو غير صالحة.')
        with self._db() as db:
            db.execute('INSERT INTO task_checkpoints(chat_id,payload_json,updated_at) VALUES(?,?,?) '
                       'ON CONFLICT(chat_id) DO UPDATE SET payload_json=excluded.payload_json, updated_at=excluded.updated_at',
                       (chat_id,data,utc_now()))

    def get_checkpoint(self, chat_id: str) -> dict | None:
        with self._db() as db:
            row=db.execute('SELECT payload_json FROM task_checkpoints WHERE chat_id=?',(chat_id,)).fetchone()
        if not row:return None
        try:
            result=json.loads(row['payload_json'])
            return result if isinstance(result,dict) else None
        except (TypeError,ValueError):return None

    def clear_checkpoint(self, chat_id: str) -> None:
        with self._db() as db:
            db.execute('DELETE FROM task_checkpoints WHERE chat_id=?',(chat_id,))
