"""Trusted built-in local specialist registry (no execution permissions of its own)."""
from dataclasses import dataclass
import json

@dataclass(frozen=True)
class Specialist:
    name: str
    scope: str
    extensions: tuple[str,...]

SPECIALISTS = (
    Specialist("مراجع البرمجة", "صحة المنطق والأخطاء وقابلية الصيانة", (".py",".js",".ts",".dart",".java",".kt",".cs",".cpp",".go",".rs")),
    Specialist("مدقق الأمان", "الصلاحيات والمدخلات والأسرار وحدود الثقة", ("*",)),
    Specialist("مهندس الأنظمة", "عقود الوحدات والاعتماديات والإعدادات", ("*",)),
    Specialist("مهندس البيانات", "سلامة البيانات والمعاملات والتزامن", (".py",".sql",".js",".ts",".dart",".java",".kt")),
    Specialist("مهندس الواجهة", "RTL والإتاحة وحالات التفاعل", (".html",".css",".js",".ts",".dart")),
    Specialist("مختبر الجودة", "تغطية الاختبارات والفشل وقابلية التحقق", ("*",)),
)

def requested(request):
    return any(x in request.lower() for x in ("كل المهارات","جميع المهارات","الوكلاء المتخصص","جميع الوكلاء","all skills","all agents"))

def validate_findings(response, role, path, start, end):
    """Accept only model claims tied to the exact supplied source range."""
    try:
        data=json.loads(response.get('content',''))
        if not isinstance(data,list):return None
        out=[]
        for f in data[:8]:
            if not isinstance(f,dict) or type(f.get('line')) is not int or not start<=f['line']<=end:
                return None
            if not isinstance(f.get('finding'),str) or not f['finding'].strip():return None
            out.append({'role':role.name,'path':path,'line':f['line'],'finding':f['finding'][:500]})
        return out
    except (TypeError,ValueError):
        return None
