
from datetime import datetime
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    phone = db.Column(db.String(10), nullable=False)
    password = db.Column(db.String(255), nullable=False)

    role = db.Column(db.String(20), nullable=False)


class Donation(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    donor_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    ngo_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    volunteer_id = db.Column(db.Integer, db.ForeignKey("user.id"))

    food_name = db.Column(db.String(150), nullable=False)
    quantity = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)

    pickup_address = db.Column(db.String(300), nullable=False)
    pickup_lat = db.Column(db.Float)
    pickup_lng = db.Column(db.Float)

    receiver_name = db.Column(db.String(100))
    receiver_phone = db.Column(db.String(10))
    receiver_address = db.Column(db.String(300))
    receiver_lat = db.Column(db.Float)
    receiver_lng = db.Column(db.Float)

    distance_km = db.Column(db.Float, default=0)
    transport_fee = db.Column(db.Integer, default=0)

    payment_order_id = db.Column(db.String(150))
    payment_status = db.Column(
        db.String(30), default="pending"
    )

    live_lat = db.Column(db.Float)
    live_lng = db.Column(db.Float)
    location_updated_at = db.Column(db.DateTime)

    status = db.Column(
        db.String(40), default="Available"
    )

    created_at = db.Column(
        db.DateTime, default=datetime.utcnow
    )
