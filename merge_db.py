"""Merge the latest data from factory_app.db-wal into factory_app.db before building."""
import sqlite3, sys
try:
    c = sqlite3.connect("factory_app.db")
    busy, log, done = c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    orders = c.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    ok = c.execute("PRAGMA integrity_check").fetchone()[0]
    c.close()
    print(f"Database merged: orders={orders}, integrity={ok}, busy={busy}")
    if busy:
        print("WARNING: the program is still open and using the database. Close it and run build.bat again.")
        sys.exit(1)
    if ok != "ok":
        print("WARNING: database integrity problem. Open the program once and accept the repair, then build again.")
        sys.exit(1)
except Exception as e:
    print("Could not merge the database:", e)
    sys.exit(1)
