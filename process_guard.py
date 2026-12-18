"""Bounded output and process-tree cleanup; not a privilege sandbox."""
from __future__ import annotations
import os, shutil, signal, subprocess, sys, tempfile, time
from pathlib import Path
from tool_results import CommandResult

ALLOWED={'python','python.exe','py','py.exe','pytest','pytest.exe','git','git.exe',
         'flutter','flutter.bat','dart','dart.exe','node','node.exe','npm','npm.cmd',
         'npx','npx.cmd','pip','pip.exe'}

def executable(name: str, root: Path) -> str:
    if name.casefold() not in ALLOWED or '/' in name or '\\' in name:
        raise PermissionError('اسم برنامج غير مسموح، لا تستخدم مساراً تنفيذياً.')
    if name.casefold() in ('python','python.exe','py','py.exe'):
        return sys.executable
    # Ignore relative and workspace-controlled PATH entries.
    paths=[]
    for entry in os.environ.get('PATH','').split(os.pathsep):
        path=Path(entry)
        if not entry or not path.is_absolute(): continue
        try:
            if path.resolve().is_relative_to(root): continue
        except OSError: continue
        paths.append(entry)
    result=shutil.which(name,path=os.pathsep.join(paths))
    if not result or Path(result).resolve().is_relative_to(root):
        raise PermissionError('لم يتم العثور على البرنامج في مسار نظام موثوق خارج المشروع.')
    # .bat/.cmd are interpreted by a shell on Windows even with shell=False.
    if os.name=='nt' and Path(result).suffix.casefold() in ('.cmd','.bat'):
        raise PermissionError('ملفات CMD/BAT غير مسموحة هنا. شغّل أداة تنفيذية موثوقة يدوياً.')
    return str(Path(result).resolve())

def is_test_command(args):
    command=Path(args[0]).stem.casefold()
    tail=[x.casefold() for x in args[1:]]
    if any(x in tail for x in ('--version','--help','-h','--collect-only','--co')): return False
    if command in ('python','py'):
        return len(tail)>=2 and tail[0]=='-m' and tail[1] in ('unittest','pytest')
    if command=='pytest': return not any(x in tail for x in ('--version','--help','--collect-only'))
    return command in ('flutter','dart','npm') and bool(tail) and tail[0]=='test'

class WindowsJob:
    """Assign a child to a kill-on-close job; fallback if Windows denies assignment."""
    def __init__(self, proc):
        import ctypes as c
        from ctypes import wintypes as w
        class Basic(c.Structure):
            _fields_=[('PerProcessUserTimeLimit',c.c_longlong),('PerJobUserTimeLimit',c.c_longlong),
                      ('LimitFlags',w.DWORD),('MinimumWorkingSetSize',c.c_size_t),
                      ('MaximumWorkingSetSize',c.c_size_t),('ActiveProcessLimit',w.DWORD),
                      ('Affinity',c.c_size_t),('PriorityClass',w.DWORD),('SchedulingClass',w.DWORD)]
        class Io(c.Structure):
            _fields_=[(n,c.c_ulonglong) for n in ('ReadOperationCount','WriteOperationCount',
                      'OtherOperationCount','ReadTransferCount','WriteTransferCount','OtherTransferCount')]
        class Extended(c.Structure):
            _fields_=[('BasicLimitInformation',Basic),('IoInfo',Io),('ProcessMemoryLimit',c.c_size_t),
                      ('JobMemoryLimit',c.c_size_t),('PeakProcessMemoryUsed',c.c_size_t),
                      ('PeakJobMemoryUsed',c.c_size_t)]
        k=c.WinDLL('kernel32',use_last_error=True)
        k.CreateJobObjectW.argtypes=[c.c_void_p,w.LPCWSTR];k.CreateJobObjectW.restype=w.HANDLE
        k.SetInformationJobObject.argtypes=[w.HANDLE,c.c_int,c.c_void_p,w.DWORD]
        k.AssignProcessToJobObject.argtypes=[w.HANDLE,w.HANDLE]
        k.CloseHandle.argtypes=[w.HANDLE]
        self.kernel,self.job=k,k.CreateJobObjectW(None,None)
        if not self.job: raise OSError('CreateJobObject failed')
        info=Extended();info.BasicLimitInformation.LimitFlags=0x2000
        if not k.SetInformationJobObject(self.job,9,c.byref(info),c.sizeof(info)) or not k.AssignProcessToJobObject(self.job,int(proc._handle)):
            self.close();raise OSError('Windows Job assignment failed')
    def close(self):
        if self.job:
            self.kernel.CloseHandle(self.job);self.job=None

def run(args, root, stop_event, timeout):
    real=[executable(args[0], root),*args[1:]]
    timed_out=cancelled=limited=False; job=None
    # File output means an inherited child pipe cannot hang communicate().
    # Disk usage is monitored while the process runs; the displayed tail is bounded.
    with tempfile.TemporaryFile(mode='w+b') as output:
        options={'creationflags':subprocess.CREATE_NEW_PROCESS_GROUP} if os.name=='nt' else {'start_new_session':True}
        proc=subprocess.Popen(real,cwd=root,stdin=subprocess.DEVNULL,stdout=output,stderr=subprocess.STDOUT,shell=False,**options)
        try:
            if os.name=='nt':
                try: job=WindowsJob(proc)
                except OSError:
                    proc.kill();proc.wait(timeout=3)
                    raise PermissionError('تعذر عزل شجرة العملية في Windows؛ تم رفض التشغيل.')
            deadline=time.monotonic()+timeout
            while proc.poll() is None:
                cancelled=bool(stop_event and stop_event.is_set())
                timed_out=time.monotonic()>=deadline
                limited=os.fstat(output.fileno()).st_size > 16*1024*1024
                if cancelled or timed_out or limited: break
                time.sleep(.05)
        finally:
            if job: job.close()
            elif os.name!='nt':
                try: os.killpg(proc.pid,signal.SIGKILL)
                except ProcessLookupError: pass
            elif proc.poll() is None: proc.kill()
            try: proc.wait(timeout=3)
            except subprocess.TimeoutExpired: proc.kill()
        output.seek(0,os.SEEK_END)
        output.seek(max(0,output.tell()-10000))
        tail=output.read(10000).decode('utf-8','replace')[-5000:]
        return CommandResult(tail,exit_code=proc.returncode,timed_out=timed_out,
                             cancelled=cancelled,argv=args,is_test=is_test_command(args),
                             output_limited=limited)
