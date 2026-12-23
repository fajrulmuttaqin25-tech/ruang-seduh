import sqlite3
import app as m

conn = sqlite3.connect(m.DB_NAME)
conn.row_factory = sqlite3.Row
print("=== DB YANG DIPAKAI app.py ===")
print(m.DB_NAME)

print("\n=== ISI TABEL users ===")
for r in conn.execute("SELECT id, nama, email, role FROM users").fetchall():
    print(dict(r))
conn.close()

print("\n=== TES LOGIN KASIR LEWAT FLASK ===")
c = m.app.test_client()
res = c.post("/api/auth/login", json={"email": "kasir@ruangseduh.id", "password": "admin123"})
print("STATUS LOGIN:", res.status_code, res.get_json())

me = c.get("/api/auth/me")
print("STATUS ME:", me.status_code, me.get_json())

adm = c.get("/admin")
print("STATUS /admin:", adm.status_code, adm.headers.get("Location"))
