"""SQLite persistence layer for the factory invoicing application.

The UI keeps its familiar Python dictionaries/lists, while this module owns
the database connection, schema, migrations, and backups.  Moving to MySQL
later only requires replacing this handler; the UI does not need to know how
records are stored.
"""

from __future__ import annotations

import glob
import json
import os
import shutil
import sqlite3
from datetime import datetime
from typing import Any

try:
    from app_logger import logger
except ImportError:  # يسمح باستخدام هذا الملف بمعزل عن باقي التطبيق أيضاً
    import logging
    logger = logging.getLogger("factory_app")
    if not logger.handlers:
        logger.addHandler(logging.StreamHandler())


class DatabaseHandler:
    """Small, transactional SQLite repository for all application records.

    Item 2 (Transactions/ACID) و12 (Data Integrity): كل عملية كتابة تمر
    عبر `with self.connection:` والذي يضمن COMMIT تلقائي عند النجاح
    وROLLBACK تلقائي وكامل عند فشل أي خطوة في المنتصف، بالإضافة لتسجيل
    صريح لأي خطأ ولإجراء فحص PRAGMA integrity_check عند الطلب.
    """

    def __init__(self, db_path: str):
        self.db_path = os.path.abspath(db_path)
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self.connection = sqlite3.connect(self.db_path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.execute("PRAGMA journal_mode = WAL")
        self.connection.execute("PRAGMA synchronous = NORMAL")
        self._create_schema()
        self._migrate_schema()
        logger.info("تم فتح اتصال قاعدة البيانات: %s", self.db_path)

    def _migrate_schema(self) -> None:
        """ترقيات بسيطة لقواعد بيانات موجودة مسبقاً من نسخة أقدم من
        التطبيق، لإضافة أعمدة جديدة دون فقدان البيانات الحالية."""
        cols = [row["name"] for row in self.connection.execute("PRAGMA table_info(products)")]
        if "category" not in cols:
            self.connection.execute("ALTER TABLE products ADD COLUMN category TEXT NOT NULL DEFAULT ''")
            self.connection.commit()
            logger.info("تمت ترقية جدول products: أُضيف عمود category")

    def _create_schema(self) -> None:
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS app_state (
                state_key TEXT PRIMARY KEY,
                state_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS settings (
                setting_key TEXT PRIMARY KEY,
                setting_value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS users (
                username TEXT PRIMARY KEY,
                password TEXT NOT NULL,
                role TEXT NOT NULL,
                account_status TEXT NOT NULL DEFAULT 'نشط'
            );
            CREATE TABLE IF NOT EXISTS customers (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                phone TEXT,
                created_at TEXT,
                payload_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS suppliers (
                id INTEGER PRIMARY KEY,
                name TEXT UNIQUE NOT NULL,
                payload_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS products (
                name TEXT PRIMARY KEY,
                category TEXT NOT NULL DEFAULT '',
                payload_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS inventory (
                name TEXT PRIMARY KEY,
                unit TEXT NOT NULL DEFAULT 'قطعة',
                stock REAL NOT NULL DEFAULT 0,
                unit_cost REAL NOT NULL DEFAULT 0,
                payload_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY,
                invoice_code TEXT,
                customer_name TEXT,
                customer_phone TEXT,
                invoice_date TEXT,
                status TEXT,
                grand_total REAL NOT NULL DEFAULT 0,
                payload_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS order_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER NOT NULL,
                product_name TEXT NOT NULL,
                quantity REAL NOT NULL DEFAULT 0,
                material_name TEXT,
                material_quantity REAL NOT NULL DEFAULT 0,
                material_unit TEXT,
                payload_json TEXT NOT NULL,
                FOREIGN KEY(order_id) REFERENCES orders(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS purchases (
                id INTEGER PRIMARY KEY,
                purchase_date TEXT,
                supplier TEXT,
                item TEXT,
                quantity REAL NOT NULL DEFAULT 0,
                amount REAL NOT NULL DEFAULT 0,
                payload_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS expenses (
                id INTEGER PRIMARY KEY,
                expense_date TEXT,
                title TEXT,
                amount REAL NOT NULL DEFAULT 0,
                payload_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS damages (
                id INTEGER PRIMARY KEY,
                damage_date TEXT,
                material TEXT,
                quantity REAL NOT NULL DEFAULT 0,
                payload_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS stock_movements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                movement_date TEXT NOT NULL,
                movement_type TEXT NOT NULL,
                material TEXT NOT NULL,
                quantity REAL NOT NULL,
                unit TEXT NOT NULL,
                reference TEXT,
                payload_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS invoice_cart (
                cart_id INTEGER PRIMARY KEY,
                payload_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS invoice_prints (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                invoice_id INTEGER,
                print_type TEXT NOT NULL,
                printed_at TEXT NOT NULL,
                file_path TEXT
            );
            CREATE TABLE IF NOT EXISTS reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                report_type TEXT NOT NULL,
                report_date TEXT NOT NULL,
                payload_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS backups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                file_path TEXT NOT NULL
            );
            """
        )
        self.connection.commit()

    @staticmethod
    def _json(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)

    @staticmethod
    def _num(value: Any) -> float:
        try:
            return float(value or 0)
        except (TypeError, ValueError):
            return 0.0

    def load_state(self) -> dict[str, Any]:
        row = self.connection.execute(
            "SELECT state_json FROM app_state WHERE state_key = 'application'"
        ).fetchone()
        if not row:
            return {}
        try:
            return json.loads(row["state_json"])
        except (TypeError, json.JSONDecodeError):
            return {}

    def save_state(self, state: dict[str, Any]) -> None:
        """يحفظ كامل حالة التطبيق داخل معاملة واحدة (Transaction) آمنة:
        إما أن تنجح كل خطوات الحفظ معاً، أو تُلغى كل التغييرات تلقائياً
        (Rollback) عند حدوث أي خطأ في منتصف العملية، حتى لا يبقى الملف في
        حالة بيانات ناقصة أو متضاربة بين الجداول."""
        now = datetime.now().isoformat(timespec="seconds")
        payload = self._json(state)
        try:
            with self.connection:  # commit تلقائي عند النجاح، rollback تلقائي عند أي استثناء
                self.connection.execute(
                    """
                    INSERT INTO app_state(state_key, state_json, updated_at)
                    VALUES ('application', ?, ?)
                    ON CONFLICT(state_key) DO UPDATE SET
                        state_json=excluded.state_json,
                        updated_at=excluded.updated_at
                    """,
                    (payload, now),
                )
                self._replace_tables(state, now)
        except Exception:
            logger.exception("فشل حفظ حالة التطبيق؛ تم التراجع (rollback) عن كل التغييرات في هذه العملية")
            raise

    def _replace_tables(self, state: dict[str, Any], now: str) -> None:
        self.connection.execute("DELETE FROM settings")
        for key in ("store_settings",):
            if key in state:
                self.connection.execute(
                    "INSERT INTO settings VALUES (?, ?, ?)",
                    (key, self._json(state[key]), now),
                )

        self.connection.execute("DELETE FROM users")
        for username, user in (state.get("users") or {}).items():
            self.connection.execute(
                "INSERT INTO users(username,password,role,account_status) VALUES(?,?,?,?)",
                (username, str(user.get("pass", "")), user.get("role", ""), user.get("status", "نشط")),
            )

        for table in ("customers", "orders", "purchases", "expenses", "damages"):
            self.connection.execute(f"DELETE FROM {table}")
        self.connection.execute("DELETE FROM order_items")
        self.connection.execute("DELETE FROM suppliers")
        self.connection.execute("DELETE FROM products")
        self.connection.execute("DELETE FROM inventory")
        self.connection.execute("DELETE FROM stock_movements")
        self.connection.execute("DELETE FROM invoice_cart")

        for rec in state.get("customers") or state.get("customers_list") or []:
            self.connection.execute(
                "INSERT INTO customers(id,name,phone,created_at,payload_json) VALUES(?,?,?,?,?)",
                (rec.get("id"), rec.get("name", ""), rec.get("phone", ""), rec.get("created_at", ""), self._json(rec)),
            )
        for supplier_id, (name, rec) in enumerate((state.get("suppliers") or {}).items(), start=1):
            self.connection.execute(
                "INSERT INTO suppliers(id,name,payload_json) VALUES(?,?,?)",
                (supplier_id, name, self._json(rec)),
            )
        for name, rec in (state.get("products") or {}).items():
            self.connection.execute(
                "INSERT INTO products(name,category,payload_json) VALUES(?,?,?)",
                (name, rec.get("category", ""), self._json(rec)),
            )
        for name, rec in (state.get("raw_materials") or {}).items():
            self.connection.execute(
                "INSERT INTO inventory(name,unit,stock,unit_cost,payload_json) VALUES(?,?,?,?,?)",
                (name, rec.get("unit", "قطعة"), self._num(rec.get("stock")), self._num(rec.get("unit_cost")), self._json(rec)),
            )
        for rec in state.get("orders_list") or []:
            self.connection.execute(
                """
                INSERT INTO orders(id,invoice_code,customer_name,customer_phone,invoice_date,status,grand_total,payload_json)
                VALUES(?,?,?,?,?,?,?,?)
                """,
                (rec.get("id"), rec.get("InvoiceCode", ""), rec.get("Customer", ""), rec.get("Phone", ""),
                 rec.get("Date", ""), rec.get("PayStatus", ""), self._num(rec.get("GrandTotal")), self._json(rec)),
            )
            for item in rec.get("Items") or []:
                self.connection.execute(
                    """
                    INSERT INTO order_items(order_id,product_name,quantity,material_name,material_quantity,material_unit,payload_json)
                    VALUES(?,?,?,?,?,?,?)
                    """,
                    (rec.get("id"), item.get("Product", ""), self._num(item.get("Qty")),
                     item.get("MaterialUsed", ""), self._num(item.get("MaterialQty", item.get("SheetsUsed"))),
                     item.get("MaterialUnit", "قطعة"), self._json(item)),
                )
        for rec in state.get("purchases_list") or []:
            self.connection.execute(
                "INSERT INTO purchases(id,purchase_date,supplier,item,quantity,amount,payload_json) VALUES(?,?,?,?,?,?,?)",
                (rec.get("id"), rec.get("date", ""), rec.get("supplier", ""), rec.get("item", ""),
                 self._num(rec.get("qty")), self._num(rec.get("amount")), self._json(rec)),
            )
        for rec in state.get("expenses_list") or []:
            self.connection.execute(
                "INSERT INTO expenses(id,expense_date,title,amount,payload_json) VALUES(?,?,?,?,?)",
                (rec.get("id"), rec.get("date", ""), rec.get("title", ""), self._num(rec.get("amount")), self._json(rec)),
            )
        for rec in state.get("damages_list") or []:
            self.connection.execute(
                "INSERT INTO damages(id,damage_date,material,quantity,payload_json) VALUES(?,?,?,?,?)",
                (rec.get("id"), rec.get("date", ""), rec.get("material", ""), self._num(rec.get("qty")), self._json(rec)),
            )
        for rec in state.get("stock_movements") or []:
            self.connection.execute(
                """
                INSERT INTO stock_movements(movement_date,movement_type,material,quantity,unit,reference,payload_json)
                VALUES(?,?,?,?,?,?,?)
                """,
                (rec.get("date", now), rec.get("type", ""), rec.get("material", ""),
                 self._num(rec.get("quantity")), rec.get("unit", "قطعة"), rec.get("reference", ""), self._json(rec)),
            )
        cart = state.get("invoice_cart") or []
        if cart:
            self.connection.execute(
                "INSERT INTO invoice_cart(cart_id,payload_json,updated_at) VALUES(?,?,?)",
                (1, self._json(cart), now),
            )

    def record_invoice_print(self, invoice_id: int | None, print_type: str, file_path: str = "") -> None:
        with self.connection:
            self.connection.execute(
                "INSERT INTO invoice_prints(invoice_id,print_type,printed_at,file_path) VALUES(?,?,?,?)",
                (invoice_id, print_type, datetime.now().isoformat(timespec="seconds"), file_path),
            )

    def record_report(self, report_type: str, payload: Any) -> None:
        with self.connection:
            self.connection.execute(
                "INSERT INTO reports(report_type,report_date,payload_json) VALUES(?,?,?)",
                (report_type, datetime.now().isoformat(timespec="seconds"), self._json(payload)),
            )

    def integrity_check(self) -> tuple[bool, str]:
        """Item 12: فحص سلامة الملف. يشغّل PRAGMA integrity_check السريع
        للتأكد أن ملف SQLite لم يتلف (مثلاً بسبب إيقاف مفاجئ للجهاز أثناء
        كتابة سابقة). يرجع (سليم؟, رسالة تفصيلية)."""
        try:
            row = self.connection.execute("PRAGMA integrity_check").fetchone()
            result = row[0] if row else "unknown"
            ok = (result == "ok")
            if ok:
                logger.info("فحص سلامة قاعدة البيانات: سليمة (integrity_check = ok)")
            else:
                logger.error("فحص سلامة قاعدة البيانات فشل: %s", result)
            return ok, result
        except sqlite3.Error as e:
            logger.exception("تعذر تشغيل فحص سلامة قاعدة البيانات")
            return False, str(e)

    def backup(self, backup_dir: str | None = None, keep: int = 10) -> str:
        """Item 3 (النسخ الاحتياطي التلقائي): ينسخ ملف قاعدة البيانات إلى
        مجلد backups/ بجانب الملف الأصلي، باسم يحمل الطابع الزمني، ثم
        يحذف تلقائياً أقدم النسخ ليبقي على آخر `keep` نسخة فقط (تنظيم
        الملفات، بند 3) حتى لا يمتلئ القرص بمرور الوقت."""
        backup_dir = backup_dir or os.path.join(os.path.dirname(self.db_path), "backups")
        os.makedirs(backup_dir, exist_ok=True)

        try:
            free_mb = shutil.disk_usage(backup_dir).free / (1024 * 1024)
            if free_mb < 50:
                logger.warning("مساحة التخزين منخفضة جداً (%.1f MB)؛ سيتم تجاوز النسخة الاحتياطية التلقائية هذه المرة", free_mb)
                raise RuntimeError(f"مساحة تخزين غير كافية لإجراء نسخة احتياطية ({free_mb:.1f} MB متبقية)")
        except OSError:
            pass  # فشل فحص المساحة نفسه لا يجب أن يمنع محاولة النسخ

        self.connection.commit()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        destination = os.path.join(backup_dir, f"factory_app_{stamp}.db")
        shutil.copy2(self.db_path, destination)
        with self.connection:
            self.connection.execute(
                "INSERT INTO backups(created_at,file_path) VALUES(?,?)",
                (datetime.now().isoformat(timespec="seconds"), destination),
            )
        logger.info("تم إنشاء نسخة احتياطية تلقائية: %s", destination)

        # الاحتفاظ بآخر `keep` نسخة فقط وحذف الأقدم تلقائياً
        try:
            existing = sorted(
                glob.glob(os.path.join(backup_dir, "factory_app_*.db")),
                key=os.path.getmtime,
            )
            for old_file in existing[:-keep]:
                try:
                    os.remove(old_file)
                    logger.info("تم حذف نسخة احتياطية قديمة تلقائياً: %s", old_file)
                except OSError as e:
                    logger.warning("تعذر حذف نسخة احتياطية قديمة %s: %s", old_file, e)
        except OSError:
            pass

        return destination

    def close(self) -> None:
        try:
            self.connection.commit()
        except sqlite3.Error:
            pass
        self.connection.close()
        logger.info("تم إغلاق اتصال قاعدة البيانات")

    # يسمح باستخدام DatabaseHandler كـ context manager: `with DatabaseHandler(path) as db:`
    # لضمان إغلاق الاتصال تلقائياً حتى لو حدث خطأ (بند 11: إدارة الموارد والذاكرة)
    def __enter__(self) -> "DatabaseHandler":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()