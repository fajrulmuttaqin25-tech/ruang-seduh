import sqlite3
from werkzeug.security import generate_password_hash

conn = sqlite3.connect("ruang_seduh.db")
cur = conn.cursor()
pw_hash = generate_password_hash("admin123")

row = cur.execute("SELECT id FROM users WHERE email = ?", ("kasir@ruangseduh.id",)).fetchone()
if row:
    cur.execute(
        "UPDATE users SET nama = ?, password_hash = ?, role = ? WHERE email = ?",
        ("Kasir Ruang Seduh", pw_hash, "admin", "kasir@ruangseduh.id"),
    )
else:
    cur.execute(
        "INSERT INTO users (nama, email, password_hash, poin, role) VALUES (?, ?, ?, 0, ?)",
        ("Kasir Ruang Seduh", "kasir@ruangseduh.id", pw_hash, "admin"),
    )

conn.commit()
conn.close()
print("OK - kasir siap pakai")
