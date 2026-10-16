"""system_health.py
====================
مراقبة حالة الأجهزة وبيئة التشغيل (Environment & Health Monitoring).

يوفر هذا الملف فحصين بسيطين ورخيصين (لا يستهلكان موارد تُذكر) يمكن
استدعاؤهما عند بدء التشغيل أو دورياً أثناء عمل البرنامج:

  - check_disk_space(): يتأكد من وجود مساحة تخزين كافية في القرص الذي
    توجد عليه قاعدة البيانات، لأن نفاد المساحة أثناء الكتابة قد يؤدي
    لتلف ملف SQLite أو فقدان آخر العمليات.

  - check_process_health(): "Process Watchdog" بسيط يرصد استهلاك
    الذاكرة والمعالج للعملية الحالية، يعتمد على مكتبة psutil إن كانت
    متوفرة، ويتجاهل الفحص بأمان إن لم تكن مثبتة (بدلاً من تعطيل البرنامج).
"""

from __future__ import annotations

import os
import shutil
from typing import Optional

from app_logger import logger

try:
    import psutil  # اختيارية: قد لا تكون مثبتة على جهاز المستخدم
    PSUTIL_AVAILABLE = True
except ImportError:
    PSUTIL_AVAILABLE = False


def check_disk_space(path: str, min_free_mb: float = 200.0) -> tuple[bool, Optional[float]]:
    """يرجع (كافية؟, المساحة الحرة بالميجابايت). لا يوقف البرنامج أبداً
    حتى لو فشل الفحص نفسه (مثلاً بسبب مسار غير موجود)."""
    try:
        check_dir = path if os.path.isdir(path) else os.path.dirname(path) or "."
        usage = shutil.disk_usage(check_dir)
        free_mb = usage.free / (1024 * 1024)
        if free_mb < min_free_mb:
            logger.warning(
                "مساحة التخزين منخفضة: %.1f MB فقط متبقية عند %s (الحد الأدنى الموصى به %.0f MB)",
                free_mb, check_dir, min_free_mb,
            )
            return False, free_mb
        return True, free_mb
    except OSError as e:
        logger.error("تعذر فحص مساحة التخزين المتاحة: %s", e)
        return True, None  # لا نمنع تشغيل البرنامج بسبب فشل الفحص نفسه


def check_process_health() -> dict:
    """يرصد استهلاك الذاكرة/المعالج للعملية الحالية. يرجع dict يحتوي
    available=False إن لم تكن psutil مثبتة، حتى يستطيع المستدعي تجاهل
    النتيجة بأمان."""
    if not PSUTIL_AVAILABLE:
        return {"available": False}
    try:
        proc = psutil.Process(os.getpid())
        mem_mb = proc.memory_info().rss / (1024 * 1024)
        cpu_percent = proc.cpu_percent(interval=0.05)
        result = {"available": True, "memory_mb": mem_mb, "cpu_percent": cpu_percent}
        # عتبة تحذيرية بسيطة: تطبيق سطح مكتب Tkinter من المفترض ألا يتجاوز
        # هذا الاستهلاك في الاستخدام العادي؛ تجاوزها لا يوقف شيئاً، فقط يُسجَّل
        if mem_mb > 500:
            logger.warning("استهلاك ذاكرة مرتفع للتطبيق: %.1f MB", mem_mb)
        return result
    except Exception as e:
        logger.error("تعذر فحص حالة العملية (process watchdog): %s", e)
        return {"available": False}
