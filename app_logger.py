"""app_logger.py
================
طبقة تسجيل مركزية (Centralized Logging) للتطبيق.

بدلاً من استخدام print() المبعثر في كل مكان (الذي يختفي بمجرد إغلاق
البرنامج ولا يفيد في تشخيص مشاكل المستخدمين لاحقاً)، هذا الملف يوفر
logger واحد يُستخدم في كل أنحاء التطبيق، يكتب في:
  - ملف دوّار (Rotating File) داخل مجلد logs/ بجانب البرنامج، بحد أقصى
    2MB لكل ملف و5 نسخ احتياطية، حتى لا تكبر ملفات السجلات إلى ما لا نهاية.
  - الطرفية (Console) للأخطاء والتحذيرات فقط أثناء التطوير.

كما يوفر install_global_exception_hook() لالتقاط أي استثناء غير متوقع
(Uncaught Exception) في أي مكان بالبرنامج بدلاً من أن يتسبب في إغلاق
مفاجئ بدون أي أثر يوضح للمطور ماذا حدث.
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import sys
import traceback
from datetime import datetime

APP_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(APP_DIR, "logs")
LOG_FILE = os.path.join(LOG_DIR, "app.log")


def _ensure_log_dir() -> None:
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
    except OSError:
        # إن تعذر إنشاء مجلد السجلات (مثلاً بسبب صلاحيات النظام)، لا نريد
        # أن يمنع ذلك تشغيل التطبيق نفسه؛ سنعتمد فقط على المخرجات الطرفية.
        pass


def setup_logger(name: str = "factory_app") -> logging.Logger:
    """ينشئ (أو يعيد استخدام) logger واحد للتطبيق كاملاً."""
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger  # تم إعداده مسبقاً، لا نكرر الإضافة

    logger.setLevel(logging.DEBUG)
    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    _ensure_log_dir()
    try:
        file_handler = logging.handlers.RotatingFileHandler(
            LOG_FILE, maxBytes=2_000_000, backupCount=5, encoding="utf-8"
        )
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(fmt)
        logger.addHandler(file_handler)
    except OSError:
        pass

    console_handler = logging.StreamHandler(sys.stderr)
    console_handler.setLevel(logging.WARNING)
    console_handler.setFormatter(fmt)
    logger.addHandler(console_handler)

    logger.propagate = False
    return logger


# logger جاهز للاستيراد المباشر: from app_logger import logger
logger = setup_logger()


def install_global_exception_hook(on_crash=None) -> None:
    """يلتقط أي استثناء غير معالج في أي مكان بالتطبيق (بدلاً من انهيار
    صامت بدون أي سجل)، يكتبه في ملف السجل، ثم (اختيارياً) يستدعي دالة
    on_crash لعرض رسالة للمستخدم قبل إعادة رفع السلوك الافتراضي."""

    def _hook(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        logger.critical(
            "استثناء غير متوقع لم تتم معالجته (Uncaught Exception):\n%s",
            "".join(traceback.format_exception(exc_type, exc_value, exc_tb)),
        )
        if on_crash is not None:
            try:
                on_crash(exc_type, exc_value, exc_tb)
            except Exception:
                logger.exception("فشل on_crash handler نفسه")
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = _hook


def log_call_errors(context: str = ""):
    """Decorator بسيط: يسجل أي استثناء يحدث داخل دالة معينة مع اسمها،
    بدلاً من كتلة try/except مكررة يدوياً في كل مكان."""

    def decorator(func):
        def wrapper(*args, **kwargs):
            try:
                return func(*args, **kwargs)
            except Exception:
                logger.exception("خطأ أثناء تنفيذ %s (%s)", func.__name__, context)
                raise

        wrapper.__name__ = getattr(func, "__name__", "wrapped")
        wrapper.__doc__ = getattr(func, "__doc__", None)
        return wrapper

    return decorator


def timestamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
