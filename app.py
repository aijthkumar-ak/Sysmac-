import os
import sqlite3
from functools import wraps
from datetime import datetime, date, timedelta
from zoneinfo import ZoneInfo
from flask import (
    Flask, render_template, request, redirect, url_for,
    session, jsonify, flash, abort
)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.middleware.proxy_fix import ProxyFix

app = Flask(__name__)

# Production must use a strong secret and admin password from environment variables.
IS_PRODUCTION = os.environ.get("FLASK_ENV", "").lower() == "production"
SECRET_KEY = os.environ.get("SECRET_KEY")
ADMIN_ID = os.environ.get("ADMIN_ID", "ADMIN001")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD") or (None if IS_PRODUCTION else "Admin@123")
if IS_PRODUCTION and (not SECRET_KEY or not ADMIN_PASSWORD):
    raise RuntimeError("Production requires SECRET_KEY and ADMIN_PASSWORD environment variables")
app.secret_key = SECRET_KEY or "local-development-only-change-before-deploying"
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=IS_PRODUCTION,
    PERMANENT_SESSION_LIFETIME=timedelta(hours=10),
)
# Nginx terminates HTTPS in front of Gunicorn on the EC2 instance.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

# Mount an EBS volume at /var/lib/workforce and keep the database there.
DATABASE = os.environ.get("DATABASE_PATH", "workforce.db")
ADMIN_PASSWORD_HASH = generate_password_hash(ADMIN_PASSWORD) if ADMIN_PASSWORD else None
LOCAL_TZ = ZoneInfo(os.environ.get("APP_TIMEZONE", "Asia/Kolkata"))


def get_db():
    folder = os.path.dirname(os.path.abspath(DATABASE))
    os.makedirs(folder, exist_ok=True)
    conn = sqlite3.connect(DATABASE, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def now_text():
    return datetime.now(LOCAL_TZ).strftime("%Y-%m-%d %H:%M:%S")


def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS employees (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                employee_id TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                mobile TEXT DEFAULT '',
                status TEXT DEFAULT 'Active',
                latitude REAL,
                longitude REAL,
                location_updated TEXT,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS leaves (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                employee_id TEXT NOT NULL,
                employee_name TEXT NOT NULL,
                from_date TEXT NOT NULL,
                to_date TEXT NOT NULL,
                reason TEXT NOT NULL,
                status TEXT DEFAULT 'Pending',
                applied_at TEXT NOT NULL,
                reviewed_at TEXT,
                FOREIGN KEY(employee_id) REFERENCES employees(employee_id)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                employee_id TEXT NOT NULL,
                work_date TEXT NOT NULL,
                check_in TEXT,
                check_out TEXT,
                UNIQUE(employee_id, work_date),
                FOREIGN KEY(employee_id) REFERENCES employees(employee_id)
            )
        """)


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("role") != "admin":
            if request.path.startswith("/api/"):
                return jsonify({"error": "Admin access required"}), 403
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def employee_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("role") != "employee":
            if request.path.startswith("/api/"):
                return jsonify({"error": "Employee access required"}), 403
            abort(403)
        return view(*args, **kwargs)
    return wrapped


@app.route("/", methods=["GET"])
def index():
    if session.get("role") == "admin":
        return redirect(url_for("admin_dashboard"))
    if session.get("role") == "employee":
        return redirect(url_for("employee_dashboard"))
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        user_id = request.form.get("user_id", "").strip()
        password = request.form.get("password", "")

        # Admin credentials are configured through environment variables.
        if user_id == ADMIN_ID and ADMIN_PASSWORD_HASH and check_password_hash(ADMIN_PASSWORD_HASH, password):
            session.clear()
            session["user_id"] = ADMIN_ID
            session["role"] = "admin"
            session["name"] = "Administrator"
            session.permanent = True
            return redirect(url_for("admin_dashboard"))

        with get_db() as conn:
            employee = conn.execute(
                "SELECT * FROM employees WHERE employee_id = ? AND status = 'Active'",
                (user_id,)
            ).fetchone()

        if employee and check_password_hash(employee["password"], password):
            session.clear()
            session["user_id"] = employee["employee_id"]
            session["role"] = "employee"
            session["name"] = employee["name"]
            session.permanent = True
            return redirect(url_for("employee_dashboard"))

        flash("Invalid ID or password, or account is inactive.", "error")

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/dashboard")
@login_required
def dashboard():
    if session.get("role") == "admin":
        return redirect(url_for("admin_dashboard"))
    return redirect(url_for("employee_dashboard"))


@app.route("/admin")
@admin_required
def admin_dashboard():
    return render_template("admin_dashboard.html", admin_name=session.get("name"))


@app.route("/employee")
@employee_required
def employee_dashboard():
    with get_db() as conn:
        employee = conn.execute(
            "SELECT employee_id, name, mobile FROM employees WHERE employee_id = ?",
            (session["user_id"],)
        ).fetchone()
        today = datetime.now(LOCAL_TZ).date().isoformat()
        attendance = conn.execute(
            "SELECT * FROM attendance WHERE employee_id = ? AND work_date = ?",
            (session["user_id"], today)
        ).fetchone()
        leaves = conn.execute(
            "SELECT * FROM leaves WHERE employee_id = ? ORDER BY id DESC LIMIT 10",
            (session["user_id"],)
        ).fetchall()
    return render_template(
        "employee_dashboard.html",
        employee=employee,
        attendance=attendance,
        leaves=leaves,
        today=today
    )


@app.route("/admin/employees", methods=["POST"])
@admin_required
def add_employee():
    name = request.form.get("name", "").strip()
    employee_id = request.form.get("employee_id", "").strip().upper()
    password = request.form.get("password", "")
    mobile = request.form.get("mobile", "").strip()

    if not name or not employee_id or len(password) < 6:
        flash("Enter name, employee ID and a password with at least 6 characters.", "error")
        return redirect(url_for("admin_dashboard"))

    try:
        with get_db() as conn:
            conn.execute("""
                INSERT INTO employees (name, employee_id, password, mobile, created_at)
                VALUES (?, ?, ?, ?, ?)
            """, (name, employee_id, generate_password_hash(password), mobile, now_text()))
        flash(f"Employee {employee_id} created successfully.", "success")
    except sqlite3.IntegrityError:
        flash("That Employee ID already exists.", "error")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/employees/<employee_id>/status", methods=["POST"])
@admin_required
def change_employee_status(employee_id):
    new_status = request.form.get("status")
    if new_status not in ("Active", "Inactive"):
        abort(400)
    with get_db() as conn:
        conn.execute("UPDATE employees SET status = ? WHERE employee_id = ?", (new_status, employee_id))
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/leaves/<int:leave_id>/<decision>", methods=["POST"])
@admin_required
def review_leave(leave_id, decision):
    if decision not in ("approve", "reject"):
        abort(400)
    status = "Approved" if decision == "approve" else "Rejected"
    with get_db() as conn:
        conn.execute(
            "UPDATE leaves SET status = ?, reviewed_at = ? WHERE id = ? AND status = 'Pending'",
            (status, now_text(), leave_id)
        )
    flash(f"Leave request {status.lower()}.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/leave/apply", methods=["POST"])
@employee_required
def apply_leave():
    from_date = request.form.get("from_date", "")
    to_date = request.form.get("to_date", "")
    reason = request.form.get("reason", "").strip()
    if not from_date or not to_date or not reason or to_date < from_date:
        flash("Please enter valid leave dates and reason.", "error")
        return redirect(url_for("employee_dashboard"))

    with get_db() as conn:
        conn.execute("""
            INSERT INTO leaves (employee_id, employee_name, from_date, to_date, reason, applied_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (session["user_id"], session["name"], from_date, to_date, reason, now_text()))
    flash("Leave application submitted.", "success")
    return redirect(url_for("employee_dashboard"))


@app.route("/attendance/<action>", methods=["POST"])
@employee_required
def attendance_action(action):
    if action not in ("checkin", "checkout"):
        abort(400)
    today = datetime.now(LOCAL_TZ).date().isoformat()
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM attendance WHERE employee_id = ? AND work_date = ?",
            (session["user_id"], today)
        ).fetchone()
        if action == "checkin":
            if row and row["check_in"]:
                flash("You have already checked in today.", "error")
            else:
                conn.execute("""
                    INSERT INTO attendance (employee_id, work_date, check_in)
                    VALUES (?, ?, ?)
                    ON CONFLICT(employee_id, work_date) DO UPDATE SET check_in = excluded.check_in
                """, (session["user_id"], today, now_text()))
                flash("Check-in recorded.", "success")
        else:
            if not row or not row["check_in"]:
                flash("Please check in first.", "error")
            elif row["check_out"]:
                flash("You have already checked out today.", "error")
            else:
                conn.execute(
                    "UPDATE attendance SET check_out = ? WHERE employee_id = ? AND work_date = ?",
                    (now_text(), session["user_id"], today)
                )
                flash("Check-out recorded.", "success")
    return redirect(url_for("employee_dashboard"))


@app.route("/api/location", methods=["POST"])
@employee_required
def update_location():
    data = request.get_json(silent=True) or {}
    try:
        lat = float(data.get("latitude"))
        lon = float(data.get("longitude"))
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError()
    except (TypeError, ValueError):
        return jsonify({"error": "Valid latitude and longitude are required"}), 400

    with get_db() as conn:
        conn.execute("""
            UPDATE employees SET latitude = ?, longitude = ?, location_updated = ?
            WHERE employee_id = ?
        """, (lat, lon, now_text(), session["user_id"]))
    return jsonify({"ok": True, "updated_at": now_text()})


@app.route("/api/employees")
@admin_required
def api_employees():
    today = datetime.now(LOCAL_TZ).date().isoformat()
    with get_db() as conn:
        employees = conn.execute("""
            SELECT e.employee_id AS id, e.name, e.status, e.latitude, e.longitude,
                   e.location_updated, a.check_in, a.check_out
            FROM employees e
            LEFT JOIN attendance a
              ON a.employee_id = e.employee_id AND a.work_date = ?
            ORDER BY e.name
        """, (today,)).fetchall()

        pending = conn.execute("SELECT COUNT(*) AS n FROM leaves WHERE status = 'Pending'").fetchone()["n"]
        total = len(employees)
        active = sum(1 for e in employees if e["status"] == "Active" and e["check_in"] and not e["check_out"])
        late = 0  # Late rules depend on the company's configured shift start time.
        sos = 0   # SOS feature is not enabled in this starter version.

        result = []
        for e in employees:
            if e["check_out"]:
                attendance_status = "Completed"
            elif e["check_in"]:
                attendance_status = "Checked In"
            else:
                attendance_status = "Not Checked In"
            result.append({
                "id": e["id"], "name": e["name"], "status": e["status"],
                "attendance": attendance_status,
                "latitude": e["latitude"], "longitude": e["longitude"],
                "location_updated": e["location_updated"]
            })

    return jsonify({
        "total": total, "checkin": active, "late": late, "sos": sos,
        "pending_leaves": pending, "employees": result
    })


@app.route("/api/leaves")
@admin_required
def api_leaves():
    with get_db() as conn:
        rows = conn.execute("""
            SELECT id, employee_id, employee_name, from_date, to_date, reason, status, applied_at
            FROM leaves ORDER BY id DESC
        """).fetchall()
    return jsonify([dict(row) for row in rows])


@app.errorhandler(403)
def forbidden(_error):
    return render_template("error.html", code=403, message="You do not have permission to access this page."), 403


@app.errorhandler(404)
def not_found(_error):
    return render_template("error.html", code=404, message="The page you requested was not found."), 404


@app.get("/health")
def health():
    # Lightweight endpoint for uptime checks and reverse-proxy health checks.
    try:
        with get_db() as conn:
            conn.execute("SELECT 1").fetchone()
        return jsonify({"status": "ok"})
    except sqlite3.Error:
        app.logger.exception("Database health check failed")
        return jsonify({"status": "error"}), 503


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
