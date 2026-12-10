
import os
import sqlite3
import hmac
import hashlib
import math
from datetime import datetime, timezone
from functools import wraps

import requests
import razorpay

from dotenv import load_dotenv
from flask import (
    Flask, render_template, request, redirect,
    url_for, flash, session, jsonify, g, abort
)
from werkzeug.security import generate_password_hash, check_password_hash


# =====================================================
# CONFIGURATION
# =====================================================

load_dotenv()

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DATABASE = os.path.join(BASE_DIR, "database.db")

app = Flask(__name__)

app.secret_key = os.getenv(
    "SECRET_KEY",
    "change-this-secret-key-before-deployment"
)

app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

RATE_PER_KM = float(os.getenv("TRANSPORT_RATE_PER_KM", "10"))
MIN_TRANSPORT_FEE = int(os.getenv("MIN_TRANSPORT_FEE", "0"))

RAZORPAY_KEY_ID = os.getenv("RAZORPAY_KEY_ID", "")
RAZORPAY_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET", "")

razorpay_client = None

if RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET:
    razorpay_client = razorpay.Client(
        auth=(RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET)
    )


# =====================================================
# DATABASE CONNECTION
# =====================================================

def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")

    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)

    if db is not None:
        db.close()


# =====================================================
# DATABASE INITIALIZATION AND MIGRATION
# =====================================================

def init_db():

    db = get_db()

    db.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            phone TEXT NOT NULL,
            password TEXT NOT NULL,
            role TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS donations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            donor_id INTEGER NOT NULL,
            food_name TEXT NOT NULL,
            quantity TEXT NOT NULL,
            food_type TEXT NOT NULL,
            expiry_time TEXT NOT NULL,
            pickup_address TEXT NOT NULL,
            pickup_lat REAL,
            pickup_lng REAL,
            description TEXT,
            status TEXT NOT NULL DEFAULT 'Available',
            claimed_by INTEGER,
            receiver_name TEXT,
            receiver_address TEXT,
            receiver_city TEXT,
            receiver_pincode TEXT,
            receiver_phone TEXT,
            receiver_lat REAL,
            receiver_lng REAL,
            distance_km REAL,
            rate_per_km REAL,
            transport_fee_paise INTEGER,
            payment_status TEXT NOT NULL DEFAULT 'Not Required',
            razorpay_order_id TEXT,
            razorpay_payment_id TEXT,
            assigned_volunteer INTEGER,
            live_lat REAL,
            live_lng REAL,
            location_updated_at TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY(donor_id) REFERENCES users(id),
            FOREIGN KEY(claimed_by) REFERENCES users(id),
            FOREIGN KEY(assigned_volunteer) REFERENCES users(id)
        )
    """)

    # Add missing columns to older databases.
    existing_columns = {
        row["name"]
        for row in db.execute(
            "PRAGMA table_info(donations)"
        ).fetchall()
    }

    missing_columns = {
        "pickup_lat": "REAL",
        "pickup_lng": "REAL",
        "receiver_lat": "REAL",
        "receiver_lng": "REAL",
        "distance_km": "REAL",
        "rate_per_km": "REAL",
        "transport_fee_paise": "INTEGER",
        "payment_status": "TEXT NOT NULL DEFAULT 'Not Required'",
        "razorpay_order_id": "TEXT",
        "razorpay_payment_id": "TEXT",
        "assigned_volunteer": "INTEGER",
        "live_lat": "REAL",
        "live_lng": "REAL",
        "location_updated_at": "TEXT"
    }

    for column, column_type in missing_columns.items():

        if column not in existing_columns:

            db.execute(
                f"ALTER TABLE donations ADD COLUMN {column} {column_type}"
            )

    # Keep old NGO claim information.
    existing_columns = {
        row["name"]
        for row in db.execute(
            "PRAGMA table_info(donations)"
        ).fetchall()
    }

    if "claimed_by" not in existing_columns:
        db.execute(
            "ALTER TABLE donations ADD COLUMN claimed_by INTEGER"
        )

    db.execute("""
        CREATE INDEX IF NOT EXISTS idx_donations_volunteer
        ON donations(assigned_volunteer)
    """)

    db.execute("""
        CREATE INDEX IF NOT EXISTS idx_donations_status
        ON donations(status)
    """)

    # Create initial administrator if not already present.
    admin_email = os.getenv("ADMIN_EMAIL", "admin@example.com")
    admin_password = os.getenv(
        "ADMIN_PASSWORD",
        "ChangeThisAdminPassword123"
    )

    admin = db.execute(
        "SELECT id FROM users WHERE email = ?",
        (admin_email,)
    ).fetchone()

    if not admin:

        db.execute("""
            INSERT INTO users
            (name, email, phone, password, role, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            "Administrator",
            admin_email,
            "9999999999",
            generate_password_hash(admin_password),
            "admin",
            datetime.now(timezone.utc).isoformat()
        ))

    db.commit()


# =====================================================
# AUTHENTICATION
# =====================================================

def login_required(function):

    @wraps(function)
    def wrapper(*args, **kwargs):

        if not session.get("user_id"):
            flash("Please log in first.", "error")
            return redirect(url_for("login"))

        return function(*args, **kwargs)

    return wrapper


def role_required(*roles):

    def decorator(function):

        @wraps(function)
        @login_required
        def wrapper(*args, **kwargs):

            if session.get("role") not in roles:
                abort(403)

            return function(*args, **kwargs)

        return wrapper

    return decorator


def current_user():
    if not session.get("user_id"):
        return None

    return get_db().execute(
        "SELECT * FROM users WHERE id = ?",
        (session["user_id"],)
    ).fetchone()


# =====================================================
# TEMPLATE HELPERS
# =====================================================

@app.context_processor
def inject_template_values():

    return {
        "razorpay_key_id": RAZORPAY_KEY_ID,
        "rate_per_km": RATE_PER_KM,
        "money_rupees": lambda paise: f"{(paise or 0) / 100:.2f}"
    }


# =====================================================
# DISTANCE CALCULATION
# =====================================================

def calculate_road_distance(
    pickup_lat,
    pickup_lng,
    receiver_lat,
    receiver_lng
):

    coordinates = (
        pickup_lat, pickup_lng,
        receiver_lat, receiver_lng
    )

    if any(value is None for value in coordinates):
        raise ValueError("Both pickup and receiver GPS locations are required.")

    if not all(
        math.isfinite(float(value))
        for value in coordinates
    ):
        raise ValueError("Invalid GPS coordinates.")

    if not (-90 <= float(pickup_lat) <= 90):
        raise ValueError("Invalid pickup latitude.")

    if not (-90 <= float(receiver_lat) <= 90):
        raise ValueError("Invalid receiver latitude.")

    if not (-180 <= float(pickup_lng) <= 180):
        raise ValueError("Invalid pickup longitude.")

    if not (-180 <= float(receiver_lng) <= 180):
        raise ValueError("Invalid receiver longitude.")

    url = (
        "https://router.project-osrm.org/route/v1/driving/"
        f"{pickup_lng},{pickup_lat};{receiver_lng},{receiver_lat}"
    )

    response = requests.get(
        url,
        params={"overview": "false"},
        timeout=20
    )

    response.raise_for_status()

    data = response.json()

    if data.get("code") != "Ok" or not data.get("routes"):
        raise ValueError("Unable to calculate road distance.")

    distance_km = data["routes"][0]["distance"] / 1000

    return round(distance_km, 2)


def calculate_transport_fee(distance_km):

    fee_rupees = max(
        MIN_TRANSPORT_FEE,
        math.ceil(distance_km * RATE_PER_KM)
    )

    return fee_rupees * 100


# =====================================================
# HOME PAGE
# =====================================================

@app.route("/")
def home():

    db = get_db()

    active_donations = db.execute("""
        SELECT * FROM donations
        WHERE status = 'Available'
        ORDER BY created_at DESC
    """).fetchall()

    return render_template(
        "index.html",
        active_donations=active_donations
    )


# =====================================================
# REGISTRATION
# =====================================================

@app.route("/register", methods=["GET", "POST"])
def register():

    if request.method == "POST":

        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")
        role = request.form.get("role", "").strip().lower()

        if not all([name, email, phone, password, role]):
            flash("Please fill all required fields.", "error")
            return redirect(url_for("register"))

        if role not in ["donor", "ngo", "volunteer"]:
            flash("Invalid account role.", "error")
            return redirect(url_for("register"))

        if len(phone) != 10 or not phone.isdigit():
            flash("Enter a valid 10-digit phone number.", "error")
            return redirect(url_for("register"))

        if len(password) < 8:
            flash("Password must contain at least 8 characters.", "error")
            return redirect(url_for("register"))

        db = get_db()

        try:

            db.execute("""
                INSERT INTO users
                (name, email, phone, password, role, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                name,
                email,
                phone,
                generate_password_hash(password),
                role,
                datetime.now(timezone.utc).isoformat()
            ))

            db.commit()

            flash("Registration successful. Please log in.", "success")

            return redirect(url_for("login"))

        except sqlite3.IntegrityError:

            db.rollback()

            flash("This email is already registered.", "error")

    return render_template("register.html")


# =====================================================
# LOGIN
# =====================================================

@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        user = get_db().execute(
            "SELECT * FROM users WHERE email = ?",
            (email,)
        ).fetchone()

        if user and check_password_hash(user["password"], password):

            session.clear()

            session["user_id"] = user["id"]
            session["name"] = user["name"]
            session["role"] = user["role"]

            flash("Login successful.", "success")

            return redirect(url_for("dashboard"))

        flash("Invalid email or password.", "error")

    return render_template("login.html")


# =====================================================
# LOGOUT
# =====================================================

@app.route("/logout")
@login_required
def logout():

    session.clear()

    flash("You have been logged out.", "success")

    return redirect(url_for("login"))


# =====================================================
# DASHBOARD REDIRECTION
# =====================================================

@app.route("/dashboard")
@login_required
def dashboard():

    role = session.get("role")

    if role == "donor":
        return redirect(url_for("donor"))

    if role == "ngo":
        return redirect(url_for("ngo"))

    if role == "volunteer":
        return redirect(url_for("volunteer"))

    if role == "admin":
        return redirect(url_for("admin"))

    abort(403)


# =====================================================
# DONOR DASHBOARD
# =====================================================

@app.route("/donor", methods=["GET", "POST"])
@role_required("donor")
def donor():

    db = get_db()

    if request.method == "POST":

        food_name = request.form.get("food_name", "").strip()
        quantity = request.form.get("quantity", "").strip()
        food_type = request.form.get("food_type", "").strip()
        expiry_time = request.form.get("expiry_time", "").strip()
        pickup_address = request.form.get("pickup_address", "").strip()
        description = request.form.get("description", "").strip()

        try:

            pickup_lat = float(request.form.get("pickup_lat"))
            pickup_lng = float(request.form.get("pickup_lng"))

            if not (
                -90 <= pickup_lat <= 90
                and -180 <= pickup_lng <= 180
            ):
                raise ValueError()

        except (TypeError, ValueError):
            flash("Please capture a valid pickup GPS location.", "error")
            return redirect(url_for("donor"))

        if not all([
            food_name, quantity, food_type,
            expiry_time, pickup_address
        ]):
            flash("Please fill all required donation details.", "error")
            return redirect(url_for("donor"))

        db.execute("""
            INSERT INTO donations (
                donor_id, food_name, quantity, food_type,
                expiry_time, pickup_address, pickup_lat,
                pickup_lng, description, status, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            session["user_id"],
            food_name,
            quantity,
            food_type,
            expiry_time,
            pickup_address,
            pickup_lat,
            pickup_lng,
            description,
            "Available",
            datetime.now(timezone.utc).isoformat()
        ))

        db.commit()

        flash("Food donation submitted successfully.", "success")

        return redirect(url_for("donor"))

    donations = db.execute("""
        SELECT * FROM donations
        WHERE donor_id = ?
        ORDER BY created_at DESC
    """, (session["user_id"],)).fetchall()

    return render_template(
        "donor.html",
        donations=donations
    )


# =====================================================
# NGO DASHBOARD
# =====================================================

@app.route("/ngo")
@role_required("ngo")
def ngo():

    db = get_db()

    available = db.execute("""
        SELECT * FROM donations
        WHERE status = 'Available'
        ORDER BY created_at DESC
    """).fetchall()

    claims = db.execute("""
        SELECT * FROM donations
        WHERE claimed_by = ?
        ORDER BY created_at DESC
    """, (session["user_id"],)).fetchall()

    return render_template(
        "ngo.html",
        available=available,
        claims=claims
    )


# =====================================================
# CLAIM DONATION
# =====================================================

@app.route("/claim/<int:donation_id>", methods=["POST"])
@role_required("ngo")
def claim_donation(donation_id):

    db = get_db()

    donation = db.execute(
        "SELECT * FROM donations WHERE id = ?",
        (donation_id,)
    ).fetchone()

    if not donation or donation["status"] != "Available":
        flash("This donation is no longer available.", "error")
        return redirect(url_for("ngo"))

    receiver_name = request.form.get("receiver_name", "").strip()
    receiver_phone = request.form.get("receiver_phone", "").strip()
    receiver_address = request.form.get("receiver_address", "").strip()
    receiver_city = request.form.get("receiver_city", "").strip()
    receiver_pincode = request.form.get("receiver_pincode", "").strip()

    try:

        receiver_lat = float(request.form.get("receiver_lat"))
        receiver_lng = float(request.form.get("receiver_lng"))

        if not (
            -90 <= receiver_lat <= 90
            and -180 <= receiver_lng <= 180
        ):
            raise ValueError()

    except (TypeError, ValueError):
        flash("Please find a valid receiver GPS location.", "error")
        return redirect(url_for("ngo"))

    if not all([
        receiver_name, receiver_phone,
        receiver_address, receiver_city,
        receiver_pincode
    ]):
        flash("Please enter all receiver details.", "error")
        return redirect(url_for("ngo"))

    if len(receiver_phone) != 10 or not receiver_phone.isdigit():
        flash("Enter a valid receiver phone number.", "error")
        return redirect(url_for("ngo"))

    if len(receiver_pincode) != 6 or not receiver_pincode.isdigit():
        flash("Enter a valid six-digit pincode.", "error")
        return redirect(url_for("ngo"))

    try:

        distance = calculate_road_distance(
            donation["pickup_lat"],
            donation["pickup_lng"],
            receiver_lat,
            receiver_lng
        )

        fee = calculate_transport_fee(distance)

    except (requests.RequestException, ValueError) as error:

        flash(f"Distance calculation failed: {error}", "error")
        return redirect(url_for("ngo"))

    cursor = db.execute("""
        UPDATE donations
        SET claimed_by = ?,
            receiver_name = ?,
            receiver_phone = ?,
            receiver_address = ?,
            receiver_city = ?,
            receiver_pincode = ?,
            receiver_lat = ?,
            receiver_lng = ?,
            distance_km = ?,
            rate_per_km = ?,
            transport_fee_paise = ?,
            payment_status = 'Pending',
            status = 'Awaiting Payment'
        WHERE id = ? AND status = 'Available'
    """, (
        session["user_id"],
        receiver_name,
        receiver_phone,
        receiver_address,
        receiver_city,
        receiver_pincode,
        receiver_lat,
        receiver_lng,
        distance,
        RATE_PER_KM,
        fee,
        donation_id
    ))

    if cursor.rowcount == 0:
        db.rollback()
        flash("This donation has already been claimed.", "error")
        return redirect(url_for("ngo"))

    db.commit()

    flash("Donation claimed. Donor must complete transportation payment.", "success")

    return redirect(url_for("ngo"))


# =====================================================
# RAZORPAY CREATE ORDER
# =====================================================

@app.route("/payment/order/<int:donation_id>", methods=["POST"])
@role_required("donor")
def create_payment_order(donation_id):

    if not razorpay_client:
        return jsonify({
            "error": "Razorpay is not configured."
        }), 503

    db = get_db()

    donation = db.execute("""
        SELECT * FROM donations
        WHERE id = ? AND donor_id = ?
    """, (
        donation_id,
        session["user_id"]
    )).fetchone()

    if not donation:
        return jsonify({"error": "Donation not found."}), 404

    if donation["status"] != "Awaiting Payment":
        return jsonify({"error": "Donation is not awaiting payment."}), 400

    if donation["payment_status"] == "Paid":
        return jsonify({"error": "Payment is already completed."}), 400

    amount = donation["transport_fee_paise"] or 0

    if amount <= 0:
        return jsonify({"error": "Invalid transportation amount."}), 400

    try:

        order = razorpay_client.order.create({
            "amount": amount,
            "currency": "INR",
            "receipt": f"donation_{donation_id}"
        })

        db.execute("""
            UPDATE donations
            SET razorpay_order_id = ?
            WHERE id = ?
        """, (
            order["id"],
            donation_id
        ))

        db.commit()

        return jsonify({
            "order_id": order["id"],
            "amount": amount,
            "currency": "INR"
        })

    except Exception:
        app.logger.exception("Razorpay order creation failed.")

        return jsonify({
            "error": "Unable to create Razorpay payment order."
        }), 500


# =====================================================
# RAZORPAY PAYMENT VERIFICATION
# =====================================================

@app.route("/payment/verify", methods=["POST"])
@role_required("donor")
def verify_payment():

    data = request.get_json(silent=True) or {}

    donation_id = data.get("donation_id")
    order_id = data.get("razorpay_order_id")
    payment_id = data.get("razorpay_payment_id")
    signature = data.get("razorpay_signature")

    if not all([donation_id, order_id, payment_id, signature]):
        return jsonify({
            "success": False,
            "error": "Missing payment details."
        }), 400

    if not razorpay_client:
        return jsonify({
            "success": False,
            "error": "Razorpay is not configured."
        }), 503

    db = get_db()

    donation = db.execute("""
        SELECT * FROM donations
        WHERE id = ? AND donor_id = ?
    """, (
        donation_id,
        session["user_id"]
    )).fetchone()

    if not donation:
        return jsonify({
            "success": False,
            "error": "Donation not found."
        }), 404

    if donation["payment_status"] == "Paid":
        return jsonify({
            "success": True,
            "message": "Payment already verified."
        })

    if donation["razorpay_order_id"] != order_id:
        return jsonify({
            "success": False,
            "error": "Order ID does not match."
        }), 400

    expected_signature = hmac.new(
        RAZORPAY_KEY_SECRET.encode("utf-8"),
        f"{order_id}|{payment_id}".encode("utf-8"),
        hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(expected_signature, signature):
        return jsonify({
            "success": False,
            "error": "Invalid payment signature."
        }), 400

    try:

        # Confirm actual payment status with Razorpay.
        payment = razorpay_client.payment.fetch(payment_id)

        if payment.get("order_id") != order_id:
            raise ValueError("Payment order mismatch.")

        if payment.get("status") not in ("authorized", "captured"):
            raise ValueError("Payment has not been authorized or captured.")

        if int(payment.get("amount", 0)) != int(donation["transport_fee_paise"]):
            raise ValueError("Payment amount mismatch.")

        if payment.get("status") == "authorized":
            payment = razorpay_client.payment.capture(
                payment_id,
                int(donation["transport_fee_paise"])
            )

        if payment.get("status") != "captured":
            raise ValueError("Payment capture could not be confirmed.")

        db.execute("""
            UPDATE donations
            SET payment_status = 'Paid',
                razorpay_payment_id = ?,
                status = 'Paid - Ready for Volunteer'
            WHERE id = ? AND donor_id = ?
        """, (
            payment_id,
            donation_id,
            session["user_id"]
        ))

        db.commit()

        return jsonify({"success": True})

    except Exception:
        db.rollback()
        app.logger.exception("Payment verification failed.")

        return jsonify({
            "success": False,
            "error": "Payment could not be verified."
        }), 400


# =====================================================
# VOLUNTEER DASHBOARD
# =====================================================

@app.route("/volunteer")
@role_required("volunteer")
def volunteer():

    db = get_db()

    tasks = db.execute("""
        SELECT * FROM donations
        WHERE status = 'Paid - Ready for Volunteer'
           OR assigned_volunteer = ?
        ORDER BY created_at DESC
    """, (session["user_id"],)).fetchall()

    return render_template(
        "volunteer.html",
        tasks=tasks
    )


# =====================================================
# ACCEPT VOLUNTEER TASK
# =====================================================

@app.route("/volunteer/accept/<int:donation_id>", methods=["POST"])
@role_required("volunteer")
def accept_task(donation_id):

    db = get_db()

    cursor = db.execute("""
        UPDATE donations
        SET assigned_volunteer = ?,
            status = 'Assigned'
        WHERE id = ?
          AND status = 'Paid - Ready for Volunteer'
          AND assigned_volunteer IS NULL
    """, (
        session["user_id"],
        donation_id
    ))

    if cursor.rowcount == 0:
        db.rollback()
        flash("This delivery task is no longer available.", "error")
    else:
        db.commit()
        flash("Delivery task accepted successfully.", "success")

    return redirect(url_for("volunteer"))


# =====================================================
# START DELIVERY / COLLECT FOOD
# =====================================================

@app.route("/volunteer/start/<int:donation_id>", methods=["POST"])
@role_required("volunteer")
def start_delivery(donation_id):

    db = get_db()

    cursor = db.execute("""
        UPDATE donations
        SET status = 'Collected'
        WHERE id = ?
          AND assigned_volunteer = ?
          AND status = 'Assigned'
    """, (
        donation_id,
        session["user_id"]
    ))

    if cursor.rowcount == 0:
        db.rollback()
        flash("Unable to update collection status.", "error")
    else:
        db.commit()
        flash("Food marked as collected.", "success")

    return redirect(url_for("volunteer"))


# =====================================================
# VOLUNTEER LIVE GPS LOCATION
# =====================================================

@app.route("/volunteer/location/<int:donation_id>", methods=["POST"])
@role_required("volunteer")
def update_volunteer_location(donation_id):

    data = request.get_json(silent=True) or {}

    try:

        lat = float(data.get("lat"))
        lng = float(data.get("lng"))

        if not (
            math.isfinite(lat)
            and math.isfinite(lng)
            and -90 <= lat <= 90
            and -180 <= lng <= 180
        ):
            raise ValueError()

    except (TypeError, ValueError):
        return jsonify({
            "error": "Invalid GPS coordinates."
        }), 400

    db = get_db()

    cursor = db.execute("""
        UPDATE donations
        SET live_lat = ?,
            live_lng = ?,
            location_updated_at = ?
        WHERE id = ?
          AND assigned_volunteer = ?
          AND status = 'Collected'
    """, (
        lat,
        lng,
        datetime.now(timezone.utc).isoformat(),
        donation_id,
        session["user_id"]
    ))

    if cursor.rowcount == 0:
        db.rollback()

        return jsonify({
            "error": "You are not assigned to this active delivery."
        }), 403

    db.commit()

    return jsonify({"success": True})


# =====================================================
# COMPLETE DELIVERY
# =====================================================

@app.route("/volunteer/complete/<int:donation_id>", methods=["POST"])
@role_required("volunteer")
def complete_delivery(donation_id):

    db = get_db()

    cursor = db.execute("""
        UPDATE donations
        SET status = 'Delivered'
        WHERE id = ?
          AND assigned_volunteer = ?
          AND status = 'Collected'
    """, (
        donation_id,
        session["user_id"]
    ))

    if cursor.rowcount == 0:
        db.rollback()
        flash("Unable to complete this delivery.", "error")
    else:
        db.commit()
        flash("Food delivery completed successfully.", "success")

    return redirect(url_for("volunteer"))


# =====================================================
# TRACKING PAGE
# =====================================================

@app.route("/tracking/<int:donation_id>")
@login_required
def tracking_page(donation_id):

    db = get_db()

    donation = db.execute("""
        SELECT * FROM donations
        WHERE id = ?
    """, (donation_id,)).fetchone()

    if not donation:
        abort(404)

    user = current_user()

    allowed = (
        user["role"] == "admin"
        or donation["donor_id"] == user["id"]
        or donation["claimed_by"] == user["id"]
        or donation["assigned_volunteer"] == user["id"]
    )

    if not allowed:
        abort(403)

    return render_template(
        "tracking.html",
        donation=donation
    )


# =====================================================
# TRACKING API
# =====================================================

@app.route("/api/tracking/<int:donation_id>")
@login_required
def tracking_api(donation_id):

    db = get_db()

    donation = db.execute("""
        SELECT * FROM donations
        WHERE id = ?
    """, (donation_id,)).fetchone()

    if not donation:
        return jsonify({"error": "Donation not found."}), 404

    user = current_user()

    allowed = (
        user["role"] == "admin"
        or donation["donor_id"] == user["id"]
        or donation["claimed_by"] == user["id"]
        or donation["assigned_volunteer"] == user["id"]
    )

    if not allowed:
        return jsonify({"error": "Access denied."}), 403

    return jsonify({
        "status": donation["status"],
        "volunteer_lat": donation["live_lat"],
        "volunteer_lng": donation["live_lng"],
        "updated_at": donation["location_updated_at"]
    })


# =====================================================
# ADMIN DASHBOARD
# =====================================================

@app.route("/admin")
@role_required("admin")
def admin():

    db = get_db()

    users = db.execute("""
        SELECT id, name, email, phone, role
        FROM users
        ORDER BY id DESC
    """).fetchall()

    donations = db.execute("""
        SELECT * FROM donations
        ORDER BY created_at DESC
    """).fetchall()

    stats = {
        "users": db.execute(
            "SELECT COUNT(*) FROM users"
        ).fetchone()[0],

        "donations": db.execute(
            "SELECT COUNT(*) FROM donations"
        ).fetchone()[0]
    }

    return render_template(
        "admin.html",
        users=users,
        donations=donations,
        stats=stats
    )


# =====================================================
# ERROR HANDLERS
# =====================================================

@app.errorhandler(403)
def forbidden(error):

    return render_template(
        "base_error.html",
        message="You do not have permission to access this page."
    ), 403


@app.errorhandler(404)
def not_found(error):

    return render_template(
        "base_error.html",
        message="The requested page could not be found."
    ), 404


@app.errorhandler(500)
def internal_error(error):

    app.logger.exception("Internal server error.")

    return render_template(
        "base_error.html",
        message="An unexpected server error occurred."
    ), 500


# =====================================================
# START APPLICATION
# =====================================================

if __name__ == "__main__":

    with app.app_context():
        init_db()

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=os.getenv("FLASK_DEBUG", "false").lower() == "true"
    )
