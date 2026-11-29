import os
import sqlite3
from functools import wraps
from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash

from flask import (
    Flask, render_template, request, redirect,
    url_for, session, jsonify, flash
)

app = Flask(__name__)

app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret-key")

DATABASE = os.environ.get("DATABASE_PATH", "workforce.db")

ADMIN_ID = os.environ.get("ADMIN_ID", "ADMIN001")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "Admin@123")


# ---------------------------------
# DATABASE
# ---------------------------------

def get_db():

    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row

    return conn


def init_db():

    conn = get_db()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS employees (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            employee_id TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            mobile TEXT,
            status TEXT DEFAULT 'Active',
            assigned_location TEXT,
            latitude REAL,
            longitude REAL,
            location_updated TEXT,
            attendance_status TEXT DEFAULT 'Not Checked In',
            created_at TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS leaves (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            employee_id TEXT NOT NULL,
            employee_name TEXT,
            date TEXT NOT NULL,
            reason TEXT NOT NULL,
            status TEXT DEFAULT 'Pending',
            created_at TEXT
        )
    """)

    conn.commit()
    conn.close()


init_db()


# ---------------------------------
# LOGIN PROTECTION
# ---------------------------------

def admin_required(f):

    @wraps(f)
    def decorated(*args, **kwargs):

        if session.get("role") != "admin":
            return redirect(url_for("login"))

        return f(*args, **kwargs)

    return decorated


def employee_required(f):

    @wraps(f)
    def decorated(*args, **kwargs):

        if session.get("role") != "employee":
            return redirect(url_for("login"))

        return f(*args, **kwargs)

    return decorated


# ---------------------------------
# LOGIN PAGE
# ---------------------------------

@app.route("/")
@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        user_id = (
            request.form.get("employee_id")
            or request.form.get("username")
            or request.form.get("login_id")
            or ""
        ).strip()

        password = request.form.get("password", "")

        # ADMIN LOGIN

        if user_id == ADMIN_ID and password == ADMIN_PASSWORD:

            session.clear()

            session["role"] = "admin"
            session["employee_id"] = ADMIN_ID
            session["name"] = "Administrator"

            return redirect(url_for("dashboard"))

        # EMPLOYEE LOGIN

        conn = get_db()

        employee = conn.execute("""
            SELECT * FROM employees
            WHERE employee_id = ?
        """, (user_id,)).fetchone()

        conn.close()

        if employee:

            if employee["status"] != "Active":

                flash("Your account is deactivated.")

                return redirect(url_for("login"))

            if check_password_hash(employee["password"], password):

                session.clear()

                session["role"] = "employee"
                session["employee_id"] = employee["employee_id"]
                session["name"] = employee["name"]

                return redirect(url_for("dashboard"))

        flash("Invalid ID or Password")

    return render_template("login.html")


# ---------------------------------
# DASHBOARD
# ---------------------------------

@app.route("/dashboard")
def dashboard():

    if not session.get("role"):
        return redirect(url_for("login"))

    conn = get_db()

    if session["role"] == "admin":

        employees = conn.execute("""
            SELECT * FROM employees
            ORDER BY id DESC
        """).fetchall()

        leaves = conn.execute("""
            SELECT * FROM leaves
            ORDER BY id DESC
        """).fetchall()

        total = conn.execute("""
            SELECT COUNT(*) FROM employees
        """).fetchone()[0]

        active = conn.execute("""
            SELECT COUNT(*) FROM employees
            WHERE status = 'Active'
        """).fetchone()[0]

        pending = conn.execute("""
            SELECT COUNT(*) FROM leaves
            WHERE status = 'Pending'
        """).fetchone()[0]

        online = conn.execute("""
            SELECT COUNT(*) FROM employees
            WHERE attendance_status = 'Checked In'
        """).fetchone()[0]

        conn.close()

        return render_template(
            "dashboard.html",
            employees=employees,
            leaves=leaves,
            total_employees=total,
            active_employees=active,
            pending_leaves=pending,
            online_employees=online
        )

    # EMPLOYEE DASHBOARD

    employee_id = session["employee_id"]

    employee = conn.execute("""
        SELECT * FROM employees
        WHERE employee_id = ?
    """, (employee_id,)).fetchone()

    my_leaves = conn.execute("""
        SELECT * FROM leaves
        WHERE employee_id = ?
        ORDER BY id DESC
    """, (employee_id,)).fetchall()

    conn.close()

    if not employee:
        session.clear()
        return redirect(url_for("login"))

    latest_leave = my_leaves[0]["status"] if my_leaves else "No Request"

    return render_template(
        "dashboard.html",
        my_leaves=my_leaves,
        leave_status=latest_leave,
        assigned_location=employee["assigned_location"],
        attendance_status=employee["attendance_status"]
    )


# ---------------------------------
# ADMIN CREATE EMPLOYEE
# ---------------------------------

@app.route("/admin/create-employee", methods=["POST"])
@admin_required
def create_employee():

    name = request.form.get("name", "").strip()
    employee_id = request.form.get("employee_id", "").strip()
    password = request.form.get("password", "")
    mobile = request.form.get("mobile", "").strip()

    if not name or not employee_id or not password:

        flash("All required fields must be filled.")

        return redirect(url_for("dashboard"))

    hashed_password = generate_password_hash(password)

    conn = get_db()

    try:

        conn.execute("""
            INSERT INTO employees
            (name, employee_id, password, mobile, status, created_at)
            VALUES (?, ?, ?, ?, 'Active', ?)
        """, (
            name,
            employee_id,
            hashed_password,
            mobile,
            datetime.now().isoformat()
        ))

        conn.commit()

        flash("Employee account created successfully.")

    except sqlite3.IntegrityError:

        flash("Employee ID already exists.")

    finally:

        conn.close()

    return redirect(url_for("dashboard"))


# ---------------------------------
# ACTIVATE / DEACTIVATE
# ---------------------------------

@app.route("/admin/toggle-employee/<int:id>", methods=["POST"])
@admin_required
def toggle_employee(id):

    conn = get_db()

    employee = conn.execute("""
        SELECT * FROM employees WHERE id = ?
    """, (id,)).fetchone()

    if employee:

        new_status = (
            "Inactive"
            if employee["status"] == "Active"
            else "Active"
        )

        conn.execute("""
            UPDATE employees
            SET status = ?
            WHERE id = ?
        """, (new_status, id))

        conn.commit()

    conn.close()

    return redirect(url_for("dashboard"))


# ---------------------------------
# EMPLOYEE APPLY LEAVE
# ---------------------------------

@app.route("/employee/apply-leave", methods=["POST"])
@employee_required
def apply_leave():

    date = request.form.get("date")
    reason = request.form.get("reason", "").strip()

    if not date or not reason:

        flash("Please enter leave date and reason.")

        return redirect(url_for("dashboard"))

    employee_id = session["employee_id"]
    employee_name = session["name"]

    conn = get_db()

    conn.execute("""
        INSERT INTO leaves
        (employee_id, employee_name, date, reason, status, created_at)
        VALUES (?, ?, ?, ?, 'Pending', ?)
    """, (
        employee_id,
        employee_name,
        date,
        reason,
        datetime.now().isoformat()
    ))

    conn.commit()
    conn.close()

    flash("Leave request submitted successfully.")

    return redirect(url_for("dashboard"))


# ---------------------------------
# ADMIN APPROVE LEAVE
# ---------------------------------

@app.route("/admin/leave/<int:id>/approve", methods=["POST"])
@admin_required
def approve_leave(id):

    conn = get_db()

    conn.execute("""
        UPDATE leaves
        SET status = 'Approved'
        WHERE id = ?
    """, (id,))

    conn.commit()
    conn.close()

    return redirect(url_for("dashboard"))


# ---------------------------------
# ADMIN REJECT LEAVE
# ---------------------------------

@app.route("/admin/leave/<int:id>/reject", methods=["POST"])
@admin_required
def reject_leave(id):

    conn = get_db()

    conn.execute("""
        UPDATE leaves
        SET status = 'Rejected'
        WHERE id = ?
    """, (id,))

    conn.commit()
    conn.close()

    return redirect(url_for("dashboard"))


# ---------------------------------
# ADMIN ASSIGN LOCATION
# ---------------------------------

@app.route("/admin/assign-location/<int:id>", methods=["POST"])
@admin_required
def assign_location(id):

    location = request.form.get("location", "").strip()

    conn = get_db()

    conn.execute("""
        UPDATE employees
        SET assigned_location = ?
        WHERE id = ?
    """, (location, id))

    conn.commit()
    conn.close()

    return redirect(url_for("dashboard"))


# ---------------------------------
# EMPLOYEE UPDATE LIVE LOCATION
# ---------------------------------

@app.route("/employee/update-location", methods=["POST"])
@employee_required
def update_location():

    data = request.get_json(silent=True) or {}

    latitude = data.get("latitude")
    longitude = data.get("longitude")

    try:

        latitude = float(latitude)
        longitude = float(longitude)

        if not (-90 <= latitude <= 90):
            raise ValueError()

        if not (-180 <= longitude <= 180):
            raise ValueError()

    except (TypeError, ValueError):

        return jsonify({
            "success": False,
            "message": "Invalid location"
        }), 400

    conn = get_db()

    conn.execute("""
        UPDATE employees
        SET latitude = ?,
            longitude = ?,
            location_updated = ?,
            attendance_status = 'Checked In'
        WHERE employee_id = ?
        AND status = 'Active'
    """, (
        latitude,
        longitude,
        datetime.now().isoformat(),
        session["employee_id"]
    ))

    conn.commit()
    conn.close()

    return jsonify({
        "success": True,
        "message": "Location updated"
    })


# ---------------------------------
# ADMIN LIVE LOCATION API
# ---------------------------------

@app.route("/admin/live-locations")
@admin_required
def live_locations():

    conn = get_db()

    employees = conn.execute("""
        SELECT name, employee_id, latitude,
               longitude, location_updated
        FROM employees
        WHERE status = 'Active'
    """).fetchall()

    conn.close()

    return jsonify([dict(row) for row in employees])


# ---------------------------------
# LOGOUT
# ---------------------------------

@app.route("/api/logout")
def logout():

    session.clear()

    return redirect(url_for("login"))


# ---------------------------------
# RUN APPLICATION
# ---------------------------------

if __name__ == "__main__":

    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000)),
        debug=False
    )
