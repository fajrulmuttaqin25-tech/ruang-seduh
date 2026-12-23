import csv
import io
import os
import sqlite3
import uuid
from datetime import datetime
from functools import wraps
from flask import Flask, Response, render_template, request, jsonify, session, redirect, url_for
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "ruang-seduh-dev-secret-key")
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024  # 2 MB

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_NAME = os.path.join(BASE_DIR, "ruang_seduh.db")
UPLOAD_DIR = os.path.join(BASE_DIR, "static", "uploads")
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}


def get_db():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def ensure_column(cur, table, column, definition):
    cols = [r[1] for r in cur.execute(f"PRAGMA table_info({table})").fetchall()]
    if column not in cols:
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def init_db():
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    conn = get_db()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nama TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            poin INTEGER DEFAULT 0,
            role TEXT DEFAULT 'customer'
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nama_kategori TEXT NOT NULL UNIQUE
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS menus (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category_id INTEGER NOT NULL,
            nama_menu TEXT NOT NULL,
            deskripsi TEXT,
            harga INTEGER NOT NULL,
            gambar_url TEXT,
            is_available INTEGER DEFAULT 1,
            FOREIGN KEY (category_id) REFERENCES categories(id)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kode_antrean TEXT,
            user_id INTEGER,
            nama_pemesan TEXT,
            tipe_pesanan TEXT NOT NULL,
            nomor_meja TEXT,
            subtotal_harga INTEGER DEFAULT 0,
            diskon_poin INTEGER DEFAULT 0,
            poin_ditukar INTEGER DEFAULT 0,
            total_harga INTEGER NOT NULL,
            poin_didapat INTEGER DEFAULT 0,
            poin_settled INTEGER DEFAULT 0,
            status TEXT DEFAULT 'pending',
            metode_bayar TEXT NOT NULL,
            status_bayar TEXT DEFAULT 'belum_bayar',
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS order_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL,
            menu_id INTEGER NOT NULL,
            qty INTEGER NOT NULL,
            catatan TEXT,
            subtotal INTEGER NOT NULL,
            FOREIGN KEY (order_id) REFERENCES orders(id),
            FOREIGN KEY (menu_id) REFERENCES menus(id)
        )
    """)

    ensure_column(cur, "orders", "kode_antrean", "TEXT")
    ensure_column(cur, "orders", "nama_pemesan", "TEXT")
    ensure_column(cur, "orders", "subtotal_harga", "INTEGER DEFAULT 0")
    ensure_column(cur, "orders", "diskon_poin", "INTEGER DEFAULT 0")
    ensure_column(cur, "orders", "poin_ditukar", "INTEGER DEFAULT 0")
    ensure_column(cur, "orders", "poin_settled", "INTEGER DEFAULT 0")
    ensure_column(cur, "orders", "status_bayar", "TEXT DEFAULT 'belum_bayar'")

    if cur.execute("SELECT COUNT(*) FROM categories").fetchone()[0] == 0:
        cur.executemany(
            "INSERT INTO categories (nama_kategori) VALUES (?)",
            [("Coffee",), ("Non-Coffee",), ("Snack",)],
        )
        cur.executemany(
            """
            INSERT INTO menus (category_id, nama_menu, deskripsi, harga, gambar_url, is_available)
            VALUES (?, ?, ?, ?, '', 1)
            """,
            [
                (1, "Es Kopi Susu Seduh", "Espresso house blend dengan susu segar dan gula aren.", 22000),
                (1, "Americano", "Espresso ganda dengan air dingin atau panas.", 18000),
                (1, "Caramel Latte", "Espresso, susu creamy, dan sirup karamel.", 26000),
                (2, "Matcha Latte", "Bubuk matcha pilihan dengan susu segar.", 25000),
                (2, "Chocolate Signature", "Cokelat pekat dengan rasa manis seimbang.", 24000),
                (3, "Croissant Butter", "Pastry renyah berlapis mentega.", 20000),
            ],
        )

    demo_accounts = [
        ("Kasir Ruang Seduh", "kasir@ruangseduh.id", "admin123", 0, "admin"),
        ("Budi Pratama", "budi@example.com", "user123", 40, "customer"),
    ]
    for nama, email, pw, poin, role in demo_accounts:
        pw_hash = generate_password_hash(pw)
        existing = cur.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            cur.execute(
                "UPDATE users SET nama = ?, password_hash = ?, role = ? WHERE email = ?",
                (nama, pw_hash, role, email),
            )
        else:
            cur.execute(
                "INSERT INTO users (nama, email, password_hash, poin, role) VALUES (?, ?, ?, ?, ?)",
                (nama, email, pw_hash, poin, role),
            )

    conn.commit()
    conn.close()


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            return jsonify({"error": "Silakan login terlebih dahulu."}), 401
        return fn(*args, **kwargs)
    return wrapper


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        uid = session.get("user_id")
        if not uid:
            return jsonify({"error": "Unauthorized"}), 401
        conn = get_db()
        u = conn.execute("SELECT role FROM users WHERE id = ?", (uid,)).fetchone()
        conn.close()
        if not u or u["role"] != "admin":
            return jsonify({"error": "Khusus admin/kasir"}), 403
        return fn(*args, **kwargs)
    return wrapper


def next_queue_code(cur, today_str):
    count = cur.execute(
        "SELECT COUNT(*) FROM orders WHERE substr(created_at, 1, 10) = ?",
        (today_str,),
    ).fetchone()[0]
    return f"RS-{count + 1:03d}"


@app.errorhandler(413)
def handle_large_file(e):
    return jsonify({"error": "Ukuran foto maksimal 2 MB."}), 413


@app.errorhandler(Exception)
def handle_exception(e):
    return jsonify({"error": f"Server error: {str(e)}"}), 500


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/admin")
def admin_page():
    uid = session.get("user_id")
    if not uid:
        return redirect(url_for("index"))
    conn = get_db()
    u = conn.execute("SELECT id, nama, email, role FROM users WHERE id = ?", (uid,)).fetchone()
    conn.close()
    if not u or u["role"] != "admin":
        return redirect(url_for("index"))
    return render_template("admin.html", admin_user=dict(u))


@app.route("/api/auth/me")
def me():
    uid = session.get("user_id")
    if not uid:
        return jsonify({"user": None})
    conn = get_db()
    u = conn.execute("SELECT id, nama, email, poin, role FROM users WHERE id = ?", (uid,)).fetchone()
    conn.close()
    return jsonify({"user": dict(u) if u else None})


@app.route("/api/auth/register", methods=["POST"])
def register():
    data = request.get_json(silent=True) or {}
    nama = (data.get("nama") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = (data.get("password") or "").strip()

    if not nama:
        return jsonify({"error": "Nama wajib diisi."}), 400
    if not email:
        return jsonify({"error": "Email wajib diisi."}), 400
    if len(password) < 6:
        return jsonify({"error": "Password minimal 6 karakter."}), 400

    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO users (nama, email, password_hash, poin, role) VALUES (?, ?, ?, 0, 'customer')",
            (nama, email, generate_password_hash(password)),
        )
        uid = cur.lastrowid
        conn.commit()
    except sqlite3.IntegrityError:
        conn.close()
        return jsonify({"error": "Email sudah terdaftar. Coba login atau pakai email lain."}), 409

    u = conn.execute("SELECT id, nama, email, poin, role FROM users WHERE id = ?", (uid,)).fetchone()
    conn.close()
    session["user_id"] = u["id"]
    return jsonify({"user": dict(u)}), 201


@app.route("/api/auth/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = (data.get("password") or "").strip()

    if not email or not password:
        return jsonify({"error": "Email dan password wajib diisi."}), 400

    conn = get_db()
    u = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    conn.close()
    if not u or not check_password_hash(u["password_hash"], password):
        return jsonify({"error": "Email atau password salah."}), 401

    session["user_id"] = u["id"]
    return jsonify({
        "user": {
            "id": u["id"],
            "nama": u["nama"],
            "email": u["email"],
            "poin": u["poin"],
            "role": u["role"],
        }
    })


@app.route("/api/auth/logout", methods=["POST"])
def logout():
    session.pop("user_id", None)
    return jsonify({"message": "Logout berhasil"})


@app.route("/api/menus")
@login_required
def get_menus():
    conn = get_db()
    cats = [dict(r) for r in conn.execute("SELECT * FROM categories ORDER BY id").fetchall()]
    menus = [dict(r) for r in conn.execute("""
        SELECT m.*, c.nama_kategori FROM menus m
        JOIN categories c ON m.category_id = c.id ORDER BY m.id
    """).fetchall()]
    conn.close()
    return jsonify({"categories": cats, "menus": menus})


@app.route("/api/admin/summary")
@admin_required
def admin_summary():
    today = datetime.now().strftime("%Y-%m-%d")
    conn = get_db()
    row = conn.execute(
        """
        SELECT
            COUNT(*) AS total_order,
            COALESCE(SUM(CASE WHEN status != 'dibatalkan' THEN total_harga ELSE 0 END), 0) AS omzet,
            COALESCE(SUM(CASE WHEN status IN ('pending', 'diproses', 'siap_diambil') THEN 1 ELSE 0 END), 0) AS aktif
        FROM orders
        WHERE substr(created_at, 1, 10) = ?
        """,
        (today,),
    ).fetchone()
    conn.close()
    return jsonify(dict(row))


@app.route("/api/admin/menus", methods=["POST"])
@admin_required
def create_menu():
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    if request.content_type and "multipart/form-data" in request.content_type:
        category_id = request.form.get("category_id")
        nama_menu = (request.form.get("nama_menu") or "").strip()
        deskripsi = (request.form.get("deskripsi") or "").strip()
        harga = int(request.form.get("harga") or 0)
        file = request.files.get("gambar")
    else:
        data = request.get_json(silent=True) or {}
        category_id = data.get("category_id")
        nama_menu = (data.get("nama_menu") or "").strip()
        deskripsi = (data.get("deskripsi") or "").strip()
        harga = int(data.get("harga") or 0)
        file = None

    if not category_id or not nama_menu or harga <= 0:
        return jsonify({"error": "Kategori, nama menu, dan harga valid wajib diisi."}), 400

    gambar_url = ""
    if file and file.filename:
        if not allowed_file(file.filename):
            return jsonify({"error": "Format foto harus PNG, JPG, JPEG, atau WEBP."}), 400
        ext = secure_filename(file.filename).rsplit(".", 1)[1].lower()
        fname = f"{uuid.uuid4().hex}.{ext}"
        file.save(os.path.join(UPLOAD_DIR, fname))
        gambar_url = f"/static/uploads/{fname}"

    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO menus (category_id, nama_menu, deskripsi, harga, gambar_url, is_available) VALUES (?, ?, ?, ?, ?, 1)",
        (category_id, nama_menu, deskripsi, harga, gambar_url),
    )
    menu_id = cur.lastrowid
    conn.commit()
    conn.close()
    return jsonify({"id": menu_id, "gambar_url": gambar_url, "message": "Menu ditambahkan"}), 201


@app.route("/api/admin/menus/<int:menu_id>", methods=["PATCH", "DELETE"])
@admin_required
def manage_menu(menu_id):
    conn = get_db()
    cur = conn.cursor()
    if request.method == "DELETE":
        in_use = cur.execute("SELECT COUNT(*) FROM order_items WHERE menu_id = ?", (menu_id,)).fetchone()[0]
        if in_use > 0:
            cur.execute("UPDATE menus SET is_available = 0 WHERE id = ?", (menu_id,))
            conn.commit()
            conn.close()
            return jsonify({"message": "Menu sudah ada di riwayat pesanan, otomatis dinonaktifkan."})
        row = cur.execute("SELECT gambar_url FROM menus WHERE id = ?", (menu_id,)).fetchone()
        if row and row["gambar_url"] and row["gambar_url"].startswith("/static/uploads/"):
            fpath = os.path.join(BASE_DIR, row["gambar_url"].lstrip("/"))
            if os.path.exists(fpath):
                os.remove(fpath)
        cur.execute("DELETE FROM menus WHERE id = ?", (menu_id,))
        conn.commit()
        conn.close()
        return jsonify({"message": "Menu dihapus"})

    data = request.get_json(silent=True) or {}
    harga = int(data.get("harga") or 0)
    if harga <= 0:
        conn.close()
        return jsonify({"error": "Harga tidak valid."}), 400
    cur.execute("UPDATE menus SET harga = ? WHERE id = ?", (harga, menu_id))
    conn.commit()
    conn.close()
    return jsonify({"id": menu_id, "harga": harga})


@app.route("/api/admin/menus/<int:menu_id>/toggle", methods=["PATCH"])
@admin_required
def toggle_menu(menu_id):
    conn = get_db()
    m = conn.execute("SELECT is_available FROM menus WHERE id = ?", (menu_id,)).fetchone()
    if not m:
        conn.close()
        return jsonify({"error": "Menu tidak ditemukan."}), 404
    new_val = 0 if m["is_available"] else 1
    conn.execute("UPDATE menus SET is_available = ? WHERE id = ?", (new_val, menu_id))
    conn.commit()
    conn.close()
    return jsonify({"id": menu_id, "is_available": new_val})


@app.route("/api/admin/orders/export.csv")
@admin_required
def export_orders_csv():
    conn = get_db()
    rows = conn.execute("""
        SELECT o.id, o.kode_antrean, o.created_at,
               COALESCE(NULLIF(TRIM(o.nama_pemesan), ''), u.nama, 'Guest') AS pelanggan,
               o.tipe_pesanan, o.nomor_meja, o.metode_bayar, o.status_bayar,
               o.subtotal_harga, o.diskon_poin, o.total_harga, o.status
        FROM orders o
        LEFT JOIN users u ON o.user_id = u.id
        ORDER BY o.id DESC
    """).fetchall()
    conn.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "id", "kode_antrean", "created_at", "pelanggan", "tipe_pesanan",
        "nomor_meja", "metode_bayar", "status_bayar", "subtotal_harga",
        "diskon_poin", "total_harga", "status"
    ])
    for r in rows:
        writer.writerow([r[k] for k in r.keys()])

    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=ruang_seduh_orders.csv"},
    )


@app.route("/api/orders", methods=["GET", "POST"])
@login_required
def orders_route():
    uid = session.get("user_id")
    if request.method == "GET":
        status_filter = (request.args.get("status") or "").strip()
        q = (request.args.get("q") or "").strip().lower()
        conn = get_db()
        u = conn.execute("SELECT role FROM users WHERE id = ?", (uid,)).fetchone()
        if u and u["role"] == "admin":
            if status_filter and status_filter != "all":
                rows = conn.execute("""
                    SELECT o.*, u.nama AS nama_user FROM orders o
                    LEFT JOIN users u ON o.user_id = u.id
                    WHERE o.status = ? ORDER BY o.id DESC
                """, (status_filter,)).fetchall()
            else:
                rows = conn.execute("""
                    SELECT o.*, u.nama AS nama_user FROM orders o
                    LEFT JOIN users u ON o.user_id = u.id ORDER BY o.id DESC
                """).fetchall()
        else:
            rows = conn.execute("""
                SELECT o.*, u.nama AS nama_user FROM orders o
                LEFT JOIN users u ON o.user_id = u.id
                WHERE o.user_id = ? ORDER BY o.id DESC
            """, (uid,)).fetchall()

        orders = [dict(r) for r in rows]
        for o in orders:
            items = conn.execute("""
                SELECT oi.*, m.nama_menu FROM order_items oi
                JOIN menus m ON oi.menu_id = m.id WHERE oi.order_id = ?
            """, (o["id"],)).fetchall()
            o["items"] = [dict(i) for i in items]
            if not o.get("kode_antrean"):
                o["kode_antrean"] = f"RS-{o['id']:03d}"
            if not o.get("nama_pemesan"):
                o["nama_pemesan"] = o.get("nama_user") or "Guest"
            if not o.get("status_bayar"):
                o["status_bayar"] = "belum_bayar"
        conn.close()

        if q:
            orders = [
                o for o in orders
                if q in (o.get("kode_antrean") or "").lower()
                or q in (o.get("nama_pemesan") or "").lower()
                or q in (o.get("nomor_meja") or "").lower()
            ]
        return jsonify(orders)

    data = request.get_json(silent=True) or {}
    items = data.get("items") or []
    if not items:
        return jsonify({"error": "Keranjang masih kosong."}), 400

    tipe = data.get("tipe_pesanan", "dine_in")
    meja = (data.get("nomor_meja") or "").strip()
    bayar = data.get("metode_bayar", "qris")
    redeem_10_poin = bool(data.get("redeem_10_poin"))
    nama_pemesan = (data.get("nama_pemesan") or "").strip()

    conn = get_db()
    cur = conn.cursor()

    user_row = conn.execute("SELECT nama, poin FROM users WHERE id = ?", (uid,)).fetchone()
    if not nama_pemesan:
        nama_pemesan = (user_row["nama"] if user_row else "") or "Pelanggan"

    subtotal = 0
    prepared = []
    for it in items:
        menu_id = it.get("menu_id")
        qty = int(it.get("qty") or 0)
        if qty <= 0:
            continue
        m = conn.execute("SELECT id, harga, is_available FROM menus WHERE id = ?", (menu_id,)).fetchone()
        if not m or not m["is_available"]:
            conn.close()
            return jsonify({"error": "Ada menu yang tidak tersedia."}), 400
        sub = m["harga"] * qty
        subtotal += sub
        prepared.append((menu_id, qty, (it.get("catatan") or "").strip(), sub))

    if not prepared:
        conn.close()
        return jsonify({"error": "Item pesanan tidak valid."}), 400

    poin_ditukar = 0
    diskon_poin = 0
    if redeem_10_poin and user_row and user_row["poin"] >= 10:
        poin_ditukar = 10
        diskon_poin = min(5000, subtotal)

    total = max(0, subtotal - diskon_poin)
    poin_didapat = total // 10000
    now_dt = datetime.now()
    now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    kode_antrean = next_queue_code(cur, now_dt.strftime("%Y-%m-%d"))
    status_bayar = "lunas" if bayar == "qris" else "belum_bayar"

    cur.execute(
        """
        INSERT INTO orders (
            kode_antrean, user_id, nama_pemesan, tipe_pesanan, nomor_meja,
            subtotal_harga, diskon_poin, poin_ditukar, total_harga,
            poin_didapat, poin_settled, status, metode_bayar, status_bayar, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'pending', ?, ?, ?)
        """,
        (
            kode_antrean, uid, nama_pemesan, tipe, meja,
            subtotal, diskon_poin, poin_ditukar, total,
            poin_didapat, bayar, status_bayar, now_str,
        ),
    )
    order_id = cur.lastrowid
    for menu_id, qty, catatan, sub in prepared:
        cur.execute(
            "INSERT INTO order_items (order_id, menu_id, qty, catatan, subtotal) VALUES (?, ?, ?, ?, ?)",
            (order_id, menu_id, qty, catatan, sub),
        )
    if poin_ditukar > 0 or poin_didapat > 0:
        cur.execute(
            "UPDATE users SET poin = MAX(0, poin - ? + ?) WHERE id = ?",
            (poin_ditukar, poin_didapat, uid),
        )
    conn.commit()
    conn.close()
    return jsonify({
        "order_id": order_id,
        "kode_antrean": kode_antrean,
        "nama_pemesan": nama_pemesan,
        "subtotal_harga": subtotal,
        "diskon_poin": diskon_poin,
        "total_harga": total,
        "poin_didapat": poin_didapat,
        "status_bayar": status_bayar,
    }), 201


@app.route("/api/orders/<int:order_id>/status", methods=["PATCH"])
@admin_required
def update_status(order_id):
    data = request.get_json(silent=True) or {}
    st = data.get("status")
    if st not in ("pending", "diproses", "siap_diambil", "selesai", "dibatalkan"):
        return jsonify({"error": "Status tidak valid."}), 400

    conn = get_db()
    cur = conn.cursor()
    o = cur.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if not o:
        conn.close()
        return jsonify({"error": "Pesanan tidak ditemukan."}), 404

    prev_status = o["status"]
    uid = o["user_id"]
    poin_ditukar = o["poin_ditukar"] or 0
    poin_didapat = o["poin_didapat"] or 0
    settled = int(o["poin_settled"] or 0)

    if uid and st == "dibatalkan" and prev_status != "dibatalkan" and settled == 1:
        cur.execute(
            "UPDATE users SET poin = MAX(0, poin + ? - ?) WHERE id = ?",
            (poin_ditukar, poin_didapat, uid),
        )
        settled = 0
    elif uid and prev_status == "dibatalkan" and st != "dibatalkan" and settled == 0:
        cur.execute(
            "UPDATE users SET poin = MAX(0, poin - ? + ?) WHERE id = ?",
            (poin_ditukar, poin_didapat, uid),
        )
        settled = 1

    cur.execute(
        "UPDATE orders SET status = ?, poin_settled = ? WHERE id = ?",
        (st, settled, order_id),
    )
    conn.commit()
    conn.close()
    return jsonify({"status": st, "poin_settled": settled})


@app.route("/api/orders/<int:order_id>/payment", methods=["PATCH"])
@admin_required
def update_payment_status(order_id):
    data = request.get_json(silent=True) or {}
    sb = data.get("status_bayar")
    if sb not in ("belum_bayar", "lunas"):
        return jsonify({"error": "Status bayar tidak valid."}), 400
    conn = get_db()
    cur = conn.execute("UPDATE orders SET status_bayar = ? WHERE id = ?", (sb, order_id))
    conn.commit()
    conn.close()
    if cur.rowcount == 0:
        return jsonify({"error": "Pesanan tidak ditemukan."}), 404
    return jsonify({"status_bayar": sb})

_db_initialized = False


def ensure_db_initialized():
    global _db_initialized
    if _db_initialized:
        return
    init_db()
    _db_initialized = True


ensure_db_initialized()

if __name__ == "__main__":
    ensure_db_initialized()
    port = int(os.environ.get("PORT", 5050))
    app.run(host="0.0.0.0", port=port, debug=os.environ.get("FLASK_DEBUG", "1") == "1")