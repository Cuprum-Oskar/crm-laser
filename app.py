from __future__ import annotations

import os
import csv
import io
import smtplib
from email.message import EmailMessage
from datetime import datetime, timedelta

from flask import (
    Flask, request, redirect, url_for, render_template_string,
    abort, Response, flash, send_from_directory
)
from flask_sqlalchemy import SQLAlchemy
from flask_login import (
    LoginManager, login_user, logout_user, login_required, current_user, UserMixin
)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from sqlalchemy import func, text


# ------------------------------------------------------------
# KONFIG
# ------------------------------------------------------------

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-secret-change-me")
db_url = os.environ.get("DATABASE_URL")

if db_url:
    if db_url.startswith("postgres://"):
        db_url = db_url.replace("postgres://", "postgresql://", 1)

    app.config["SQLALCHEMY_DATABASE_URI"] = db_url
else:
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///crm_laser.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)
app.config["UPLOAD_FOLDER"] = UPLOAD_DIR
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024  # 25 MB

db = SQLAlchemy(app)

login_manager = LoginManager(app)
login_manager.login_view = "login"
@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


# ------------------------------------------------------------
# MODELE
# ------------------------------------------------------------

class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="worker")  # admin / worker
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def set_password(self, password: str):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)


class Client(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(50), nullable=True)
    email = db.Column(db.String(120), nullable=True)
    age = db.Column(db.Integer, nullable=True)
    notes = db.Column(db.Text, nullable=True)

    acquisition_source = db.Column(db.String(120), nullable=True)
    future_discount_pct = db.Column(db.Float, default=0.0)

    consent_processing = db.Column(db.Boolean, default=False)
    consent_marketing = db.Column(db.Boolean, default=False)
    consent_date = db.Column(db.DateTime, nullable=True)
    consent_note = db.Column(db.String(200), nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    visits = db.relationship("Visit", backref="client", cascade="all, delete-orphan", lazy=True)
    appointments = db.relationship("Appointment", backref="client", cascade="all, delete-orphan", lazy=True)
    files = db.relationship("ClientFile", backref="client", cascade="all, delete-orphan", lazy=True)


class PriceZone(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False)
    default_price = db.Column(db.Float, default=0.0)
    active = db.Column(db.Boolean, default=True)


class Package(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False)
    discount_pct = db.Column(db.Float, default=0.0)
    note = db.Column(db.String(200), nullable=True)
    active = db.Column(db.Boolean, default=True)


class Visit(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(db.Integer, db.ForeignKey("client.id"), nullable=False)
    visit_date = db.Column(db.DateTime, default=datetime.utcnow)

    visit_kind = db.Column(db.String(20), default="new")  # new / followup
    visit_no = db.Column(db.Integer, nullable=True)

    discount_pct = db.Column(db.Float, default=None, nullable=True)
    discount_note = db.Column(db.String(200), nullable=True)

    package_id = db.Column(db.Integer, db.ForeignKey("package.id"), nullable=True)
    package = db.relationship("Package", lazy=True)

    items = db.relationship("VisitItem", backref="visit", cascade="all, delete-orphan", lazy=True)


class VisitItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    visit_id = db.Column(db.Integer, db.ForeignKey("visit.id"), nullable=False)

    zone_name = db.Column(db.String(120), nullable=False)
    zone_id = db.Column(db.Integer, db.ForeignKey("price_zone.id"), nullable=True)
    zone_ref = db.relationship("PriceZone", lazy=True)

    price = db.Column(db.Float, default=0.0)
    parameters = db.Column(db.Text, nullable=True)
    note = db.Column(db.Text, nullable=True)


class Appointment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(db.Integer, db.ForeignKey("client.id"), nullable=False)
    scheduled_at = db.Column(db.DateTime, nullable=False)

    duration_min = db.Column(db.Integer, nullable=False, default=60)

    channel = db.Column(db.String(20), default="email")
    note = db.Column(db.String(200), nullable=True)

    service_id = db.Column(db.Integer, db.ForeignKey("price_zone.id"), nullable=True)
    service_name = db.Column(db.String(120), nullable=True)
    service_ref = db.relationship("PriceZone", lazy=True)

    reminder_due_at = db.Column(db.DateTime, nullable=True)
    reminder_sent_at = db.Column(db.DateTime, nullable=True)
    status = db.Column(db.String(20), default="scheduled")


class ClientFile(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(db.Integer, db.ForeignKey("client.id"), nullable=False)

    original_name = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(255), nullable=False)

    # w DB masz NOT NULL na kind, więc tu też zawsze kind
    kind = db.Column(db.String(30), nullable=False, default="other")

    uploaded_at = db.Column(db.DateTime, default=datetime.utcnow)


# ------------------------------------------------------------
# USER LOADER (MUSI BYĆ!)
# ------------------------------------------------------------

@login_manager.user_loader
def load_user(user_id: str):
    try:
        return db.session.get(User, int(user_id))
    except Exception:
        return None


# ------------------------------------------------------------
# INIT + LEKKA MIGRACJA (SQLite bez Alembic)
# ------------------------------------------------------------

def _table_exists(table: str) -> bool:
    row = db.session.execute(
        text("SELECT name FROM sqlite_master WHERE type='table' AND name=:t"),
        {"t": table}
    ).fetchone()
    return bool(row)

def _col_exists(table: str, col: str) -> bool:
    rows = db.session.execute(text(f"PRAGMA table_info({table});")).fetchall()
    return any(r[1] == col for r in rows)

with app.app_context():
    db.create_all()

    # VISIT
    if _table_exists("visit"):
        if not _col_exists("visit", "visit_kind"):
            db.session.execute(text("ALTER TABLE visit ADD COLUMN visit_kind VARCHAR(20) DEFAULT 'new';"))
        if not _col_exists("visit", "visit_no"):
            db.session.execute(text("ALTER TABLE visit ADD COLUMN visit_no INTEGER;"))

    # APPOINTMENT
    if _table_exists("appointment"):
        if not _col_exists("appointment", "duration_min"):
            db.session.execute(text("ALTER TABLE appointment ADD COLUMN duration_min INTEGER DEFAULT 60;"))
        if not _col_exists("appointment", "service_id"):
            db.session.execute(text("ALTER TABLE appointment ADD COLUMN service_id INTEGER;"))
        if not _col_exists("appointment", "service_name"):
            db.session.execute(text("ALTER TABLE appointment ADD COLUMN service_name VARCHAR(120);"))

    # CLIENT
    if _table_exists("client"):
        if not _col_exists("client", "age"):
            db.session.execute(text("ALTER TABLE client ADD COLUMN age INTEGER;"))
        if not _col_exists("client", "acquisition_source"):
            db.session.execute(text("ALTER TABLE client ADD COLUMN acquisition_source VARCHAR(120);"))
        if not _col_exists("client", "future_discount_pct"):
            db.session.execute(text("ALTER TABLE client ADD COLUMN future_discount_pct FLOAT DEFAULT 0.0;"))
        if not _col_exists("client", "consent_processing"):
            db.session.execute(text("ALTER TABLE client ADD COLUMN consent_processing BOOLEAN DEFAULT 0;"))
        if not _col_exists("client", "consent_marketing"):
            db.session.execute(text("ALTER TABLE client ADD COLUMN consent_marketing BOOLEAN DEFAULT 0;"))
        if not _col_exists("client", "consent_date"):
            db.session.execute(text("ALTER TABLE client ADD COLUMN consent_date DATETIME;"))
        if not _col_exists("client", "consent_note"):
            db.session.execute(text("ALTER TABLE client ADD COLUMN consent_note VARCHAR(200);"))

    # CLIENT_FILE
    if _table_exists("client_file"):
        # jeżeli ktoś miał starą kolumnę file_kind -> zasil kind
        if _col_exists("client_file", "file_kind") and _col_exists("client_file", "kind"):
            db.session.execute(text("UPDATE client_file SET kind = COALESCE(kind, file_kind, 'other');"))

        # jeśli kind nie istnieje (rzadkie) – dodaj
        if not _col_exists("client_file", "kind"):
            db.session.execute(text("ALTER TABLE client_file ADD COLUMN kind VARCHAR(30) NOT NULL DEFAULT 'other';"))

        if not _col_exists("client_file", "uploaded_at"):
            db.session.execute(text("ALTER TABLE client_file ADD COLUMN uploaded_at DATETIME;"))

    db.session.commit()

    # default admin
    if User.query.count() == 0:
        u = User(username="admin", role="admin")
        u.set_password("admin123")
        db.session.add(u)
        db.session.commit()


# ------------------------------------------------------------
# NARZĘDZIA
# ------------------------------------------------------------

def pct(x):
    try:
        return float(x) if x not in (None, "",) else None
    except ValueError:
        return None

def pct0(x):
    try:
        return float(x or 0.0)
    except ValueError:
        return 0.0

def money(x):
    x = float(x or 0.0)
    return f"{x:,.2f} zł".replace(",", " ").replace(".", ",")

def parse_dt(s: str) -> datetime:
    s = (s or "").strip()
    if not s:
        return datetime.utcnow()
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    raise ValueError("Zły format daty.")

def role_required(*roles):
    def decorator(fn):
        from functools import wraps
        @wraps(fn)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                return login_manager.unauthorized()
            if current_user.role not in roles:
                abort(403)
            return fn(*args, **kwargs)
        return wrapped
    return decorator

def effective_discount_for_visit(client: Client, visit: Visit) -> float:
    if visit.discount_pct is not None:
        return float(visit.discount_pct or 0.0)
    if visit.package and visit.package.discount_pct:
        return float(visit.package.discount_pct or 0.0)
    return float(client.future_discount_pct or 0.0)

def google_calendar_template_url(title: str, details: str, start_dt: datetime, end_dt: datetime) -> str:
    import urllib.parse
    start = start_dt.strftime("%Y%m%dT%H%M%S")
    end = end_dt.strftime("%Y%m%dT%H%M%S")
    params = {"action": "TEMPLATE", "text": title, "details": details, "dates": f"{start}/{end}"}
    return "https://calendar.google.com/calendar/render?" + urllib.parse.urlencode(params)


# ------------------------------------------------------------
# SMTP (opcjonalnie)
# ------------------------------------------------------------

SMTP_HOST = os.environ.get("SMTP_HOST")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER")
SMTP_PASS = os.environ.get("SMTP_PASS")
SMTP_FROM = os.environ.get("SMTP_FROM", SMTP_USER or "no-reply@example.com")

def send_email(to_addr: str, subject: str, body: str):
    if not (SMTP_HOST and SMTP_USER and SMTP_PASS and to_addr):
        return False, "SMTP nie jest skonfigurowany albo klient nie ma email."
    msg = EmailMessage()
    msg["From"] = SMTP_FROM
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg.set_content(body)
    with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as s:
        s.starttls()
        s.login(SMTP_USER, SMTP_PASS)
        s.send_message(msg)
    return True, "Wysłano."


# ------------------------------------------------------------
# UI
# ------------------------------------------------------------

BASE = r"""
<!doctype html>
<html lang="pl">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>CRM – Cuprum Beauty Lab</title>
  <style>
    :root { --pad: 24px; }
    body { font-family: system-ui, Arial; margin:0; background:#fff; }
    a { text-decoration: none; }
    .container { width: 100%; max-width: 1600px; margin: 0 auto; padding: var(--pad); box-sizing: border-box; }
    .top { display:flex; gap:12px; align-items:center; justify-content:space-between; flex-wrap:wrap; }
    .card { border:1px solid #ddd; border-radius:12px; padding:16px; margin:12px 0; background:#fff; }
    .row { display:flex; gap:12px; flex-wrap:wrap; }
    input, textarea, select { width:100%; padding:10px; border:1px solid #ccc; border-radius:10px; box-sizing:border-box; }
    label { font-size: 12px; color:#444; }
    button { padding:10px 14px; border:0; border-radius:10px; cursor:pointer; }
    .btn { background:#111; color:#fff; }
    .btn2 { background:#eee; }
    .btn3 { background:#fff; border:1px solid #ddd; }
    table { width:100%; border-collapse: collapse; }
    th, td { border-bottom: 1px solid #eee; padding:10px; text-align:left; vertical-align:top; }
    .muted { color:#666; font-size: 13px; }
    .danger { color:#b00020; }
    .ok { color:#0a7a2f; }
    .msg { padding:10px 12px; border-radius:10px; background:#f6f6f6; margin:10px 0; }
    .pill { display:inline-block; padding:4px 10px; border-radius:999px; background:#f1f1f1; font-size:12px; }
    details > summary { cursor:pointer; user-select:none; }
    .tiny { font-size: 12px; padding: 6px 10px; border-radius: 10px; }

    .svc-combo { position: relative; }
    .svc-display { width:100%; }
    .svc-dropdown {
      position: absolute;
      top: calc(100% + 6px);
      left: 0;
      right: 0;
      border: 1px solid #ddd;
      border-radius: 12px;
      background: #fff;
      box-shadow: 0 8px 24px rgba(0,0,0,.08);
      padding: 10px;
      z-index: 999;
      display: none;
    }
    .svc-dropdown.open { display:block; }
    .svc-search { margin-bottom: 8px; }
    .svc-options { max-height: 260px; overflow:auto; }
    .svc-option { padding: 10px 10px; border-radius: 10px; cursor: pointer; }
    .svc-option:hover { background:#f5f5f5; }

    @media (max-width: 700px) {
      :root { --pad: 14px; }
      th:nth-child(3), td:nth-child(3),
      th:nth-child(4), td:nth-child(4) { display:none; }
    }
    @media print {
      .no-print { display: none !important; }
      body { background:#fff !important; }
      .card { border: 0 !important; }
      a { color: #000 !important; }
      details { display:block !important; }
      details > summary { display:none !important; }
    }
  </style>
</head>
<body>
  <div class="container">
    <div class="top">
      <div>
        <h2 style="margin:0">CRM – Cuprum Beauty Lab</h2>
        {% if current_user.is_authenticated %}
          <div class="muted">Zalogowano: <b>{{ current_user.username }}</b> ({{ current_user.role }})</div>
        {% else %}
          <div class="muted">Niezalogowany</div>
        {% endif %}
      </div>
      <div style="display:flex; gap:10px; flex-wrap:wrap;">
        {% if current_user.is_authenticated %}
          <a href="{{ url_for('index') }}"><button class="btn2">Klienci</button></a>
          <a href="{{ url_for('appointments') }}"><button class="btn2">Rezerwacje</button></a>
          <a href="{{ url_for('price_list') }}"><button class="btn2">Cennik</button></a>
          <a href="{{ url_for('new_client') }}"><button class="btn">+ Nowy klient</button></a>
          {% if current_user.role == 'admin' %}
            <a href="{{ url_for('admin_panel') }}"><button class="btn2">Admin</button></a>
          {% endif %}
          <a href="{{ url_for('logout') }}"><button class="btn2">Wyloguj</button></a>
        {% else %}
          <a href="{{ url_for('login') }}"><button class="btn">Zaloguj</button></a>
        {% endif %}
      </div>
    </div>

    {% with messages = get_flashed_messages(with_categories=true) %}
      {% if messages %}
        {% for cat, m in messages %}
          <div class="msg">{{ m }}</div>
        {% endfor %}
      {% endif %}
    {% endwith %}

    {{ body|safe }}
  </div>

<script>
function toggleById(id) {
  const el = document.getElementById(id);
  if (!el) return;
  const isHidden = (el.style.display === "none" || el.style.display === "");
  el.style.display = isHidden ? "block" : "none";
}

(function(){
  function closeAll() {
    document.querySelectorAll(".svc-dropdown.open").forEach(d => d.classList.remove("open"));
  }
  window.openServiceList = function(i) {
    closeAll();
    const dd = document.getElementById("svc_dropdown_" + i);
    if (!dd) return;
    dd.classList.add("open");
    const search = dd.querySelector(".svc-search");
    if (search) search.focus();
  };
  window.filterServiceList = function(i) {
    const dd = document.getElementById("svc_dropdown_" + i);
    if (!dd) return;
    const search = dd.querySelector(".svc-search");
    const q = (search ? search.value : "").trim().toLowerCase();
    dd.querySelectorAll(".svc-option").forEach(opt => {
      const t = (opt.getAttribute("data-text") || opt.textContent || "").toLowerCase();
      opt.style.display = t.includes(q) ? "block" : "none";
    });
  };
  window.selectService = function(i, el) {
    const id = el.getAttribute("data-id") || "";
    const name = el.getAttribute("data-name") || "";
    const price = el.getAttribute("data-price") || "";

    const hid = document.getElementById("zone_id_" + i);
    const hidPrice = document.getElementById("zone_price_" + i);
    const display = document.getElementById("svc_display_" + i);
    const priceInput = document.querySelector('input[name="price_' + i + '"]');

    if (hid) hid.value = id;
    if (hidPrice) hidPrice.value = price;
    if (display) display.value = name;
    if (priceInput && (priceInput.value === "" || priceInput.value === null)) {
      if (price !== "") priceInput.value = String(price);
    }
    closeAll();
    if (window._recalc) window._recalc();
  };
  window.clearService = function(i) {
    const hid = document.getElementById("zone_id_" + i);
    const hidPrice = document.getElementById("zone_price_" + i);
    const display = document.getElementById("svc_display_" + i);
    const priceInput = document.querySelector('input[name="price_' + i + '"]');

    if (hid) hid.value = "";
    if (hidPrice) hidPrice.value = "";
    if (display) display.value = "";
    if (priceInput) priceInput.value = "";
    closeAll();
    if (window._recalc) window._recalc();
  };

  document.addEventListener("click", (e) => {
    const t = e.target;
    if (t && t.closest && t.closest(".svc-combo")) return;
    closeAll();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeAll();
  });
})();
</script>

</body>
</html>
"""


# ------------------------------------------------------------
# AUTH
# ------------------------------------------------------------

@app.get("/login")
def login():
    body = render_template_string("""
      <div class="card">
        <h3 style="margin-top:0">Logowanie</h3>
        <form method="post" action="{{ url_for('login_post') }}">
          <div class="row">
            <div style="flex:1; min-width:220px;">
              <label>Login</label>
              <input name="username" required>
            </div>
            <div style="flex:1; min-width:220px;">
              <label>Hasło</label>
              <input name="password" type="password" required>
            </div>
          </div>
          <div style="margin-top:12px;">
            <button class="btn" type="submit">Zaloguj</button>
          </div>
          <div class="muted" style="margin-top:10px;">
            Jeśli to świeża instalacja: admin / admin123
          </div>
        </form>
      </div>
    """)
    return render_template_string(BASE, body=body)

@app.post("/login", endpoint="login_post")
def login_post():
    username = (request.form.get("username") or "").strip()
    password = request.form.get("password") or ""
    u = User.query.filter_by(username=username).first()
    if not u or not u.check_password(password):
        flash("Błędny login lub hasło.")
        return redirect(url_for("login"))
    login_user(u)
    return redirect(url_for("index"))

@app.get("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("login"))


# ------------------------------------------------------------
# KLIENCI
# ------------------------------------------------------------

@app.get("/")
@login_required
def index():
    q = (request.args.get("q") or "").strip()
    src = (request.args.get("src") or "").strip()

    query = Client.query
    if q:
        like = f"%{q}%"
        query = query.filter(
            (Client.full_name.ilike(like)) |
            (Client.phone.ilike(like)) |
            (Client.email.ilike(like))
        )
    if src:
        query = query.filter(Client.acquisition_source.ilike(f"%{src}%"))

    clients = query.order_by(Client.created_at.desc()).all()

    totals = dict(
        db.session.query(Client.id, func.coalesce(func.sum(VisitItem.price), 0.0))
        .join(Visit, Visit.client_id == Client.id)
        .join(VisitItem, VisitItem.visit_id == Visit.id)
        .group_by(Client.id)
        .all()
    )

    body = render_template_string("""
      <div class="card no-print">
        <form class="row" method="get">
          <div style="flex:2; min-width:240px;">
            <label>Szukaj (imię, tel, email)</label>
            <input name="q" value="{{ q }}" placeholder="np. Kowalska / 500... / mail@">
          </div>
          <div style="flex:1; min-width:200px;">
            <label>Źródło pozyskania</label>
            <input name="src" value="{{ src }}" placeholder="Google / IG / polecenie">
          </div>
          <div style="flex:0.5; min-width:140px; align-self:end;">
            <button class="btn" type="submit">Filtruj</button>
          </div>
        </form>
      </div>

      <div class="card">
        <h3 style="margin-top:0">Klienci ({{ clients|length }})</h3>
        <table>
          <thead>
            <tr>
              <th>Klient</th>
              <th>Kontakt</th>
              <th>Źródło</th>
              <th>RODO</th>
              <th>Rabat przyszły</th>
              <th>Łączny koszt usług (brutto)</th>
            </tr>
          </thead>
          <tbody>
            {% for c in clients %}
            <tr>
              <td>
                <a href="{{ url_for('client_card', client_id=c.id) }}"><b>{{ c.full_name }}</b></a><br>
                <span class="muted">ID: {{ c.id }}</span>
              </td>
              <td>{{ c.phone or "-" }}<br>{{ c.email or "-" }}</td>
              <td>{{ c.acquisition_source or "-" }}</td>
              <td>
                {% if c.consent_processing %}
                  <span class="pill ok">przetwarzanie OK</span>
                {% else %}
                  <span class="pill danger">brak zgody</span>
                {% endif %}
                {% if c.consent_marketing %}
                  <span class="pill ok">marketing OK</span>
                {% endif %}
              </td>
              <td>{{ "%.1f"|format(c.future_discount_pct or 0.0) }}%</td>
              <td><b>{{ money(totals.get(c.id, 0.0)) }}</b></td>
            </tr>
            {% endfor %}
          </tbody>
        </table>
      </div>
    """, clients=clients, q=q, src=src, totals=totals, money=money)

    return render_template_string(BASE, body=body)

@app.get("/client/new")
@login_required
def new_client():
    body = render_template_string("""
      <div class="card">
        <h3 style="margin-top:0">Nowy klient</h3>
        <form method="post" action="{{ url_for('create_client') }}">
          <div class="row">
            <div style="flex:2; min-width:260px;">
              <label>Imię i nazwisko *</label>
              <input name="full_name" required>
            </div>
            <div style="flex:1; min-width:220px;">
              <label>Telefon</label>
              <input name="phone">
            </div>
            <div style="flex:1; min-width:220px;">
              <label>Email (do przypomnień)</label>
              <input name="email">
            </div>
            <div style="flex:0.6; min-width:140px;">
              <label>Wiek</label>
              <input name="age" type="number" min="0" step="1" placeholder="np. 28">
            </div>
          </div>

          <div class="row" style="margin-top:10px;">
            <div style="flex:1; min-width:220px;">
              <label>Źródło pozyskania</label>
              <input name="acquisition_source" placeholder="Google / IG / Polecenie...">
            </div>
            <div style="flex:1; min-width:220px;">
              <label>Rabat na przyszłość (domyślny) %</label>
              <input name="future_discount_pct" type="number" step="0.1" value="0">
            </div>
          </div>

          <div class="row" style="margin-top:10px;">
            <div style="flex:1; min-width:220px;">
              <label><input type="checkbox" name="consent_processing"> Zgoda na przetwarzanie danych</label>
            </div>
            <div style="flex:1; min-width:220px;">
              <label><input type="checkbox" name="consent_marketing"> Zgoda marketingowa</label>
            </div>
            <div style="flex:1; min-width:220px;">
              <label>Notatka do zgód</label>
              <input name="consent_note" placeholder="np. podpisano formularz 2025-01-10">
            </div>
          </div>

          <div style="margin-top:10px;">
            <label>Notatki</label>
            <textarea name="notes" rows="4"></textarea>
          </div>

          <div style="margin-top:12px;">
            <button class="btn" type="submit">Zapisz</button>
          </div>
        </form>
      </div>
    """)
    return render_template_string(BASE, body=body)

@app.post("/client/create")
@login_required
def create_client():
    full_name = (request.form.get("full_name") or "").strip()
    if not full_name:
        abort(400, "Brak imienia i nazwiska.")

    consent_processing = bool(request.form.get("consent_processing"))
    consent_marketing = bool(request.form.get("consent_marketing"))
    consent_date = datetime.utcnow() if (consent_processing or consent_marketing) else None

    age_raw = (request.form.get("age") or "").strip()
    age_val = int(age_raw) if age_raw.isdigit() else None

    c = Client(
        full_name=full_name,
        phone=(request.form.get("phone") or "").strip() or None,
        email=(request.form.get("email") or "").strip() or None,
        age=age_val,
        notes=(request.form.get("notes") or "").strip() or None,
        acquisition_source=(request.form.get("acquisition_source") or "").strip() or None,
        future_discount_pct=pct0(request.form.get("future_discount_pct")),
        consent_processing=consent_processing,
        consent_marketing=consent_marketing,
        consent_date=consent_date,
        consent_note=(request.form.get("consent_note") or "").strip() or None,
    )
    db.session.add(c)
    db.session.commit()
    return redirect(url_for("client_card", client_id=c.id))


@app.get("/client/<int:client_id>", endpoint="client_card")
@login_required
def client_card(client_id: int):
    c = Client.query.get_or_404(client_id)
    zones = PriceZone.query.filter_by(active=True).order_by(PriceZone.name.asc()).all()
    packages = Package.query.filter_by(active=True).order_by(Package.name.asc()).all()

    visits = Visit.query.filter_by(client_id=c.id).order_by(Visit.visit_date.desc()).all()
    files = ClientFile.query.filter_by(client_id=c.id).order_by(ClientFile.uploaded_at.desc()).all()

    total_before_discounts = 0.0
    total_after_discounts = 0.0
    for v in visits:
        subtotal = sum((it.price or 0.0) for it in v.items)
        eff = effective_discount_for_visit(c, v)
        total_before_discounts += subtotal
        total_after_discounts += subtotal * (1 - eff / 100.0)

    body = render_template_string("""
      <div class="card">
        <div class="row" style="justify-content:space-between; align-items:flex-start;">
          <div style="flex:2; min-width:280px;">
            <h3 style="margin:0">{{ c.full_name }}</h3>

            {% if current_user.role == 'admin' %}
              <form method="post"
                    action="{{ url_for('delete_client', client_id=c.id) }}"
                    onsubmit="return confirm('Na pewno usunąć klienta? To usunie też wizyty, rezerwacje i pliki.');"
                    style="margin-top:10px;">
                <button class="btn2 danger" type="submit">Usuń klienta</button>
              </form>
            {% endif %}

            <div class="muted">
              Telefon: {{ c.phone or "-" }}
              | Email: {{ c.email or "-" }}
              {% if c.age %}| Wiek: <b>{{ c.age }}</b> lat{% endif %}
            </div>
            <div class="muted">Źródło: {{ c.acquisition_source or "-" }}</div>
            <div class="muted">Rabat przyszły: <b>{{ "%.1f"|format(c.future_discount_pct or 0.0) }}%</b></div>
          </div>

          <div style="flex:1; min-width:260px;">
            <div class="card" style="margin:0">
              <div class="muted">Łączny koszt usług</div>
              <div class="muted">Przed rabatami: <b>{{ money(total_before_discounts) }}</b></div>
              <div style="font-size:22px"><b>{{ money(total_after_discounts) }}</b></div>
              <div class="muted">Po rabatach (realnie)</div>
            </div>
          </div>
        </div>

        {% if c.notes %}
          <div style="margin-top:10px;">
            <div class="muted">Notatki</div>
            <div>{{ c.notes }}</div>
          </div>
        {% endif %}
      </div>

      <!-- PLIKI -->
      <div class="card">
        <h3 style="margin:0">Pliki klienta (zgody / ankieta)</h3>

        <form class="row" method="post" action="{{ url_for('client_file_upload', client_id=c.id) }}" enctype="multipart/form-data" style="margin-top:10px;">
          <div style="flex:1; min-width:220px;">
            <label>Rodzaj</label>
            <select name="file_kind">
              <option value="consent">Zgoda</option>
              <option value="medical">Ankieta medyczna</option>
              <option value="other">Inne</option>
            </select>
          </div>
          <div style="flex:2; min-width:260px;">
            <label>Plik</label>
            <input type="file" name="file" required>
          </div>
          <div style="flex:0.6; min-width:160px; align-self:end;">
            <button class="btn" type="submit">Dodaj plik</button>
          </div>
        </form>

        {% if files|length == 0 %}
          <div class="muted" style="margin-top:10px;">Brak plików.</div>
        {% else %}
          <table style="margin-top:12px;">
            <thead>
              <tr>
                <th>Nazwa</th>
                <th>Rodzaj</th>
                <th>Data</th>
                <th class="no-print">Akcje</th>
              </tr>
            </thead>
            <tbody>
              {% for f in files %}
              <tr>
                <td><b>{{ f.original_name }}</b></td>
                <td>{{ f.kind }}</td>
                <td>{{ f.uploaded_at.strftime("%Y-%m-%d %H:%M") }}</td>
                <td class="no-print">
                  <a href="{{ url_for('client_file_download', file_id=f.id) }}">Pobierz</a>
                  · <a class="danger" href="{{ url_for('client_file_delete', file_id=f.id) }}" onclick="return confirm('Usunąć plik?')">Usuń</a>
                </td>
              </tr>
              {% endfor %}
            </tbody>
          </table>
        {% endif %}
      </div>
<!-- AKTUALIZACJA DANYCH (otwierana przyciskiem Edytuj) -->
<div class="card no-print">
  <div class="row" style="justify-content:space-between; align-items:center;">
    <h3 style="margin:0">Aktualizacja danych / zgód</h3>
    <button class="btn3 tiny" type="button" onclick="toggleById('edit_box')">Edytuj</button>
  </div>

  <div id="edit_box" style="display:none; margin-top:12px;">
    <form class="row" method="post" action="{{ url_for('update_client', client_id=c.id) }}">
      <div class="row" style="width:100%;">
        <div style="flex:2; min-width:260px;">
          <label>Imię i nazwisko</label>
          <input name="full_name" value="{{ c.full_name }}">
        </div>
        <div style="flex:0.6; min-width:140px;">
          <label>Wiek</label>
          <input name="age" type="number" min="0" step="1" value="{{ c.age or '' }}">
        </div>
        <div style="flex:1; min-width:220px;">
          <label>Telefon</label>
          <input name="phone" value="{{ c.phone or '' }}">
        </div>
        <div style="flex:1; min-width:220px;">
          <label>Email</label>
          <input name="email" value="{{ c.email or '' }}">
        </div>
      </div>

      <div style="width:100%; margin-top:10px;">
        <label>Notatki</label>
        <textarea name="notes" rows="4">{{ c.notes or '' }}</textarea>
      </div>

      <div class="row" style="width:100%; margin-top:10px;">
        <div style="flex:1; min-width:220px;">
          <label>Źródło pozyskania</label>
          <input name="acquisition_source" value="{{ c.acquisition_source or '' }}">
        </div>
        <div style="flex:1; min-width:220px;">
          <label>Rabat przyszły %</label>
          <input name="future_discount_pct" type="number" step="0.1" value="{{ c.future_discount_pct or 0 }}">
        </div>
        <div style="flex:1; min-width:220px;">
          <label><input type="checkbox" name="consent_processing" {% if c.consent_processing %}checked{% endif %}> Zgoda przetwarzanie</label>
          <label><input type="checkbox" name="consent_marketing" {% if c.consent_marketing %}checked{% endif %}> Zgoda marketing</label>
        </div>
        <div style="flex:1.2; min-width:260px;">
          <label>Notatka do zgód</label>
          <input name="consent_note" value="{{ c.consent_note or '' }}">
        </div>
        <div style="flex:0.5; min-width:160px; align-self:end;">
          <button class="btn" type="submit">Zapisz</button>
        </div>
      </div>
    </form>
  </div>
</div>
      <!-- HISTORIA WIZYT -->
      <div class="card">
        <details open>
          <summary><b>Historia wizyt ({{ visits|length }})</b></summary>

          {% if not visits %}
            <div class="muted" style="margin-top:10px;">Brak wizyt.</div>
          {% endif %}

          {% for v in visits %}
            <div class="card">
              <div class="row" style="justify-content:space-between;">
                <div>
                  <b>{{ v.visit_date.strftime("%Y-%m-%d %H:%M") }}</b>
                  <div class="muted">
                    Rodzaj: <b>{{ "Nowa kuracja" if v.visit_kind == "new" else "Wizyta przypominająca" }}</b>
                    {% if v.visit_no %} · Nr wizyty: <b>{{ v.visit_no }}</b>{% endif %}
                  </div>
                </div>
                <div class="no-print">
                  <a href="{{ url_for('delete_visit', visit_id=v.id) }}" class="danger" onclick="return confirm('Usunąć wizytę?')">Usuń wizytę</a>
                </div>
              </div>

              <table style="margin-top:10px;">
                <thead>
                  <tr><th>Usługa</th><th>Cena</th><th>Parametry</th><th>Notatka</th></tr>
                </thead>
                <tbody>
                  {% set ns = namespace(subtotal=0.0) %}
                  {% for it in v.items %}
                    {% set ns.subtotal = ns.subtotal + (it.price or 0.0) %}
                    <tr>
                      <td><b>{{ it.zone_name }}</b></td>
                      <td>{{ money(it.price or 0.0) }}</td>
                      <td>{{ it.parameters or "-" }}</td>
                      <td>{{ it.note or "-" }}</td>
                    </tr>
                  {% endfor %}
                </tbody>
              </table>

              {% set eff = effective_discount_for_visit(c, v) %}
              {% set discounted = ns.subtotal * (1 - eff/100.0) %}
              <div class="row" style="margin-top:10px;">
                <div class="muted">Suma usług: <b>{{ money(ns.subtotal) }}</b></div>
                <div class="muted">Rabat efektywny: <b>{{ "%.1f"|format(eff) }}%</b></div>
                <div class="muted">Po rabacie: <b>{{ money(discounted) }}</b></div>
              </div>
            </div>
          {% endfor %}
        </details>
      </div>

      <!-- NOWA WIZYTA -->
      <div class="card">
        <h3 style="margin-top:0">Nowa wizyta</h3>

        <form method="post" action="{{ url_for('create_visit', client_id=c.id) }}">
          <div class="row">
            <div style="flex:1; min-width:220px;">
              <label>Data wizyty</label>
              <input name="visit_date" type="datetime-local">
            </div>

            <div style="flex:1; min-width:220px;">
              <label>Pakiet (opcjonalnie)</label>
              <select name="package_id">
                <option value="">— brak —</option>
                {% for p in packages %}
                  <option value="{{ p.id }}" data-discount="{{ p.discount_pct or 0.0 }}">{{ p.name }} ({{ "%.1f"|format(p.discount_pct or 0.0) }}%)</option>
                {% endfor %}
              </select>
            </div>

            <div style="flex:1; min-width:220px;">
              <label>Rabat na tę wizytę % (opcjonalnie)</label>
              <input name="discount_pct" type="number" step="0.1" placeholder="np. 10">
            </div>

            <div style="flex:2; min-width:260px;">
              <label>Opis rabatu</label>
              <input name="discount_note" placeholder="np. pakiet / urodziny / stały klient">
            </div>
          </div>

          <div class="row" style="margin-top:10px;">
            <div style="flex:1; min-width:220px;">
              <label>Rodzaj wizyty</label>
              <select name="visit_kind">
                <option value="new">Nowa kuracja</option>
                <option value="followup">Wizyta przypominająca</option>
              </select>
            </div>
            <div style="flex:1; min-width:220px;">
              <label>Nr wizyty (opcjonalnie)</label>
              <input name="visit_no" type="number" min="1" step="1" placeholder="np. 1">
            </div>
          </div>

          <h4 style="margin:14px 0 6px 0">Usługi (1..6)</h4>

          {% for i in range(1,7) %}
          <div class="row" style="margin-top:8px;">
            <div style="flex:1.2; min-width:260px;">
              <label>Usługa #{{ i }} (z cennika)</label>

              <div class="svc-combo">
                <input type="hidden" name="zone_id_{{ i }}" id="zone_id_{{ i }}">
                <input type="hidden" name="zone_price_{{ i }}" id="zone_price_{{ i }}">

                <input id="svc_display_{{ i }}"
                       class="svc-display"
                       placeholder="Wybierz usługę…"
                       autocomplete="off"
                       onfocus="openServiceList({{ i }})"
                       onclick="openServiceList({{ i }})">

                <div class="svc-dropdown" id="svc_dropdown_{{ i }}">
                  <input class="svc-search"
                         placeholder="Szukaj usługi…"
                         oninput="filterServiceList({{ i }})">

                  <div class="svc-options">
                    {% for z in zones %}
                      <div class="svc-option"
                           data-id="{{ z.id }}"
                           data-name="{{ z.name }}"
                           data-text="{{ z.name }}"
                           data-price="{{ z.default_price }}"
                           onclick="selectService({{ i }}, this)">
                        {{ z.name }} ({{ money(z.default_price) }})
                      </div>
                    {% endfor %}
                  </div>
                </div>
              </div>

              <button type="button" class="btn3 tiny" style="margin-top:6px;" onclick="clearService({{ i }})">Wyczyść</button>
            </div>

            <div style="flex:1; min-width:220px;">
              <label>lub wpisz własną nazwę #{{ i }}</label>
              <input name="zone_name_{{ i }}" placeholder="np. bikini pełne">
            </div>

            <div style="flex:0.7; min-width:160px;">
              <label>Cena #{{ i }} (puste = z cennika)</label>
              <input name="price_{{ i }}" type="number" step="0.01" placeholder="np. 250">
            </div>

            <div style="flex:1.2; min-width:260px;">
              <label>Parametry #{{ i }}</label>
              <input name="parameters_{{ i }}" placeholder="np. 16J, 10Hz, 3ms, 12mm">
            </div>

            <div style="flex:1.2; min-width:260px;">
              <label>Notatka #{{ i }}</label>
              <input name="note_{{ i }}" placeholder="np. rumień 10 min, dobra tolerancja">
            </div>
          </div>
          {% endfor %}

          <div style="margin-top:12px;">
            <button class="btn" type="submit">Zapisz wizytę</button>
          </div>
        </form>
      </div>
    """,
    c=c, visits=visits, zones=zones, packages=packages, money=money,
    effective_discount_for_visit=effective_discount_for_visit,
    total_before_discounts=total_before_discounts,
    total_after_discounts=total_after_discounts,
    files=files
    )

    return render_template_string(BASE, body=body)
@app.post("/client/<int:client_id>/update")
@login_required
def update_client(client_id: int):
    c = Client.query.get_or_404(client_id)

    c.full_name = (request.form.get("full_name") or "").strip() or c.full_name
    c.phone = (request.form.get("phone") or "").strip() or None
    c.email = (request.form.get("email") or "").strip() or None

    age_raw = (request.form.get("age") or "").strip()
    c.age = int(age_raw) if age_raw.isdigit() else None

    c.notes = (request.form.get("notes") or "").strip() or None
    c.acquisition_source = (request.form.get("acquisition_source") or "").strip() or None
    c.future_discount_pct = pct0(request.form.get("future_discount_pct"))

    new_processing = bool(request.form.get("consent_processing"))
    new_marketing = bool(request.form.get("consent_marketing"))
    if (new_processing or new_marketing) and not (c.consent_processing or c.consent_marketing):
        c.consent_date = datetime.utcnow()
    c.consent_processing = new_processing
    c.consent_marketing = new_marketing
    c.consent_note = (request.form.get("consent_note") or "").strip() or None

    db.session.commit()
    flash("Zapisano zmiany klienta.")
    return redirect(url_for("client_card", client_id=c.id))

@app.post("/client/<int:client_id>/visit/create")
@login_required
def create_visit(client_id: int):
    c = Client.query.get_or_404(client_id)

    try:
        vd = parse_dt(request.form.get("visit_date", ""))
    except ValueError as e:
        flash(str(e))
        return redirect(url_for("client_card", client_id=c.id))

    package_id = request.form.get("package_id") or None
    pkg = Package.query.get(int(package_id)) if package_id else None

    kind = (request.form.get("visit_kind") or "new").strip()
    if kind not in ("new", "followup"):
        kind = "new"

    visit_no_raw = (request.form.get("visit_no") or "").strip()
    visit_no = int(visit_no_raw) if visit_no_raw.isdigit() else None

    v = Visit(
        client_id=c.id,
        visit_date=vd,
        visit_kind=kind,
        visit_no=visit_no,
        discount_pct=pct(request.form.get("discount_pct")),
        discount_note=(request.form.get("discount_note") or "").strip() or None,
        package=pkg
    )
    db.session.add(v)
    db.session.flush()

    for i in range(1, 7):
        zone_id_raw = (request.form.get(f"zone_id_{i}") or "").strip()
        zone_id = int(zone_id_raw) if zone_id_raw.isdigit() else None
        zone_obj = PriceZone.query.get(zone_id) if zone_id else None

        zone_name = (request.form.get(f"zone_name_{i}") or "").strip()
        if zone_obj and not zone_name:
            zone_name = zone_obj.name

        if not zone_name:
            continue

        price_raw = (request.form.get(f"price_{i}") or "").strip()
        if price_raw:
            try:
                price_val = float(price_raw.replace(",", "."))
            except ValueError:
                price_val = float(zone_obj.default_price) if zone_obj else 0.0
        else:
            price_val = float(zone_obj.default_price) if zone_obj else 0.0

        it = VisitItem(
            visit_id=v.id,
            zone_name=zone_name,
            zone_ref=zone_obj,
            price=price_val,
            parameters=(request.form.get(f"parameters_{i}") or "").strip() or None,
            note=(request.form.get(f"note_{i}") or "").strip() or None,
        )
        db.session.add(it)

    db.session.commit()
    flash("Wizyta zapisana.")
    return redirect(url_for("client_card", client_id=c.id))


@app.get("/visit/<int:visit_id>/delete")
@login_required
def delete_visit(visit_id: int):
    v = Visit.query.get_or_404(visit_id)
    cid = v.client_id
    db.session.delete(v)
    db.session.commit()
    flash("Wizyta usunięta.")
    return redirect(url_for("client_card", client_id=cid))


@app.post("/client/<int:client_id>/delete")
@login_required
@role_required("admin")
def delete_client(client_id: int):
    c = Client.query.get_or_404(client_id)

    files = ClientFile.query.filter_by(client_id=c.id).all()
    for f in files:
        path = os.path.join(app.config["UPLOAD_FOLDER"], f.stored_name)
        try:
            if os.path.isfile(path):
                os.remove(path)
        except Exception:
            pass

    db.session.delete(c)
    db.session.commit()
    flash("Klient został usunięty.")
    return redirect(url_for("index"))


# ------------------------------------------------------------
# PLIKI KLIENTA
# ------------------------------------------------------------

@app.post("/client/<int:client_id>/files/upload")
@login_required
def client_file_upload(client_id: int):
    c = Client.query.get_or_404(client_id)

    f = request.files.get("file")
    if not f or not f.filename:
        flash("Nie wybrano pliku.")
        return redirect(url_for("client_card", client_id=c.id))

    kind = (request.form.get("file_kind") or "other").strip()
    if kind not in ("consent", "medical", "other"):
        kind = "other"

    original = f.filename
    safe = secure_filename(original)
    if not safe:
        flash("Nieprawidłowa nazwa pliku.")
        return redirect(url_for("client_card", client_id=c.id))

    stamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S_%f")
    stored = f"{c.id}_{stamp}_{safe}"
    path = os.path.join(app.config["UPLOAD_FOLDER"], stored)

    try:
        f.save(path)
    except Exception:
        flash("Nie udało się zapisać pliku na dysku.")
        return redirect(url_for("client_card", client_id=c.id))

    rec = ClientFile(
        client_id=c.id,
        original_name=original,
        stored_name=stored,
        kind=kind,
        uploaded_at=datetime.utcnow()
    )
    db.session.add(rec)
    db.session.commit()

    flash("Plik dodany.")
    return redirect(url_for("client_card", client_id=c.id))


@app.get("/files/<int:file_id>/download")
@login_required
def client_file_download(file_id: int):
    rec = ClientFile.query.get_or_404(file_id)
    return send_from_directory(
        app.config["UPLOAD_FOLDER"],
        rec.stored_name,
        as_attachment=True,
        download_name=rec.original_name
    )


@app.get("/files/<int:file_id>/delete")
@login_required
def client_file_delete(file_id: int):
    rec = ClientFile.query.get_or_404(file_id)
    cid = rec.client_id

    path = os.path.join(app.config["UPLOAD_FOLDER"], rec.stored_name)
    try:
        if os.path.isfile(path):
            os.remove(path)
    except Exception:
        pass

    db.session.delete(rec)
    db.session.commit()
    flash("Plik usunięty.")
    return redirect(url_for("client_card", client_id=cid))


# ------------------------------------------------------------
# CENNIK
# ------------------------------------------------------------

@app.get("/cennik")
@login_required
def price_list():
    zones = PriceZone.query.order_by(PriceZone.active.desc(), PriceZone.name.asc()).all()
    packages = Package.query.order_by(Package.active.desc(), Package.name.asc()).all()

    body = render_template_string("""
    <div class="card">
      <h3>Usługi</h3>
      <table>
        <thead><tr><th>Nazwa</th><th>Cena</th><th>Status</th></tr></thead>
        <tbody>
          {% for z in zones %}
          <tr>
            <td><b>{{ z.name }}</b></td>
            <td>{{ money(z.default_price) }}</td>
            <td>{{ "aktywna" if z.active else "nieaktywna" }}</td>
          </tr>
          {% endfor %}
        </tbody>
      </table>
    </div>

    <div class="card">
      <h3>Pakiety / promocje</h3>
      <table>
        <thead><tr><th>Nazwa</th><th>Rabat</th><th>Opis</th><th>Status</th></tr></thead>
        <tbody>
          {% for p in packages %}
          <tr>
            <td><b>{{ p.name }}</b></td>
            <td>{{ "%.1f"|format(p.discount_pct or 0.0) }}%</td>
            <td>{{ p.note or "-" }}</td>
            <td>{{ "aktywny" if p.active else "nieaktywny" }}</td>
          </tr>
          {% endfor %}
        </tbody>
      </table>
    </div>
    """, zones=zones, packages=packages, money=money)

    return render_template_string(BASE, body=body)


# ------------------------------------------------------------
# REZERWACJE
# ------------------------------------------------------------

@app.get("/appointments")
@login_required
def appointments():
    now = datetime.utcnow()
    upcoming = Appointment.query.filter(
        Appointment.status == "scheduled",
        Appointment.scheduled_at >= now - timedelta(days=1)
    ).order_by(Appointment.scheduled_at.asc()).limit(200).all()

    due = Appointment.query.filter(
        Appointment.status == "scheduled",
        Appointment.reminder_due_at != None,
        Appointment.reminder_sent_at == None,
        Appointment.reminder_due_at <= now
    ).order_by(Appointment.reminder_due_at.asc()).all()

    clients = Client.query.order_by(Client.full_name.asc()).all()
    services = PriceZone.query.filter_by(active=True).order_by(PriceZone.name.asc()).all()

    body = render_template_string("""
      <div class="card">
        <h3 style="margin-top:0">Nowa rezerwacja</h3>

        <form method="post" action="{{ url_for('appointment_create') }}">
          <div class="row">
            <div style="flex:1.5; min-width:260px;">
              <label>Klient</label>
              <select name="client_id" required>
                <option value="">— wybierz —</option>
                {% for c in clients %}
                  <option value="{{ c.id }}">{{ c.full_name }} ({{ c.phone or '-' }})</option>
                {% endfor %}
              </select>
            </div>

            <div style="flex:1.2; min-width:220px;">
              <label>Czas trwania (min)</label>
              <input name="duration_min" type="number" min="5" step="5" value="60">
            </div>

            <div style="flex:1.5; min-width:260px; position:relative;">
              <label>Usługa</label>
              <input type="hidden" name="service_id" id="appt_service_id">
              <input type="text"
                     id="appt_service_input"
                     placeholder="Wybierz usługę..."
                     autocomplete="off"
                     onfocus="openApptService()"
                     oninput="filterApptService()">

              <div id="appt_service_dropdown"
                   style="display:none; position:absolute; left:0; right:0; top:72px; z-index:50;">
                <div style="border:1px solid #ccc; border-radius:10px; background:#fff; padding:10px;">
                  <input type="text"
                         id="appt_service_search"
                         placeholder="Szukaj usługi..."
                         oninput="filterApptService()"
                         style="margin-bottom:8px;">

                  <div id="appt_service_options" style="max-height:240px; overflow:auto;">
                    <div class="appt_service_opt"
                         data-id=""
                         data-name=""
                         onclick="selectApptService(this)"
                         style="padding:8px; border-radius:8px; cursor:pointer;">
                      — brak —
                    </div>

                    {% for s in services %}
                      <div class="appt_service_opt"
                           data-id="{{ s.id }}"
                           data-name="{{ s.name }}"
                           onclick="selectApptService(this)"
                           style="padding:8px; border-radius:8px; cursor:pointer;">
                        {{ s.name }} ({{ money(s.default_price) }})
                      </div>
                    {% endfor %}
                  </div>

                  <div style="display:flex; gap:8px; margin-top:10px;">
                    <button type="button" class="btn2" onclick="clearApptService()">Wyczyść</button>
                    <button type="button" class="btn2" onclick="closeApptService()">Zamknij</button>
                  </div>
                </div>
              </div>
            </div>

            <div style="flex:1; min-width:220px;">
              <label>Termin</label>
              <input name="scheduled_at" type="datetime-local" required>
            </div>

            <div style="flex:1; min-width:220px;">
              <label>Przypomnienie (kiedy wysłać)</label>
              <input name="reminder_due_at" type="datetime-local">
            </div>

            <div style="flex:0.8; min-width:180px;">
              <label>Kanał</label>
              <select name="channel">
                <option value="email">email</option>
              </select>
            </div>

            <div style="flex:1.2; min-width:260px;">
              <label>Notatka</label>
              <input name="note" placeholder="np. 4 tygodnie po ostatnim zabiegu">
            </div>
          </div>

          <div style="margin-top:12px;">
            <button class="btn" type="submit">Zapisz rezerwację</button>
          </div>
        </form>

        <script>
          function openApptService() {
            const dd = document.getElementById("appt_service_dropdown");
            if (dd) dd.style.display = "block";
            const s = document.getElementById("appt_service_search");
            if (s) { s.value = ""; s.focus(); }
            filterApptService();
          }
          function closeApptService() {
            const dd = document.getElementById("appt_service_dropdown");
            if (dd) dd.style.display = "none";
          }
          function clearApptService() {
            const hid = document.getElementById("appt_service_id");
            const inp = document.getElementById("appt_service_input");
            if (hid) hid.value = "";
            if (inp) inp.value = "";
            filterApptService();
          }
          function selectApptService(el) {
            const id = el.getAttribute("data-id") || "";
            const name = el.getAttribute("data-name") || "";
            const hid = document.getElementById("appt_service_id");
            const inp = document.getElementById("appt_service_input");
            if (hid) hid.value = id;
            if (inp) inp.value = name || "";
            closeApptService();
          }
          function filterApptService() {
            const q1 = (document.getElementById("appt_service_input")?.value || "").toLowerCase().trim();
            const q2 = (document.getElementById("appt_service_search")?.value || "").toLowerCase().trim();
            const q = (q2 || q1);

            document.querySelectorAll("#appt_service_options .appt_service_opt").forEach(el => {
              const name = (el.getAttribute("data-name") || el.textContent || "").toLowerCase();
              if ((el.getAttribute("data-id") || "") === "") { el.style.display = ""; return; }
              el.style.display = name.includes(q) ? "" : "none";
            });
          }
          document.addEventListener("click", (e) => {
            const dd = document.getElementById("appt_service_dropdown");
            const inp = document.getElementById("appt_service_input");
            if (!dd || !inp) return;
            if (dd.style.display !== "block") return;
            const clickedInside = dd.contains(e.target) || inp.contains(e.target);
            if (!clickedInside) closeApptService();
          });
        </script>
      </div>

      <div class="card">
        <h3 style="margin-top:0">Do wysłania teraz ({{ due|length }})</h3>
        {% if due|length == 0 %}
          <div class="muted">Brak.</div>
        {% else %}
          <a href="{{ url_for('reminders_run') }}"><button class="btn">Wyślij przypomnienia</button></a>
        {% endif %}
      </div>

      <div class="card">
        <h3 style="margin-top:0">Nadchodzące rezerwacje</h3>
        <table>
          <thead>
            <tr>
              <th>Termin</th>
              <th>Klient</th>
              <th>Usługa</th>
              <th>Czas</th>
              <th>Przypomnienie</th>
              <th>Status</th>
              <th class="no-print"></th>
            </tr>
          </thead>
          <tbody>
            {% for a in upcoming %}
            <tr>
              <td><b>{{ a.scheduled_at.strftime("%Y-%m-%d %H:%M") }}</b></td>
              <td>
                <a href="{{ url_for('client_card', client_id=a.client_id) }}">{{ a.client.full_name }}</a><br>
                <span class="muted">{{ a.client.email or '-' }}</span>
              </td>
              <td>{{ a.service_name or (a.service_ref.name if a.service_ref else '-') }}</td>
              <td>{{ a.duration_min }} min</td>
              <td>
                {% if a.reminder_due_at %}
                  {{ a.reminder_due_at.strftime("%Y-%m-%d %H:%M") }}
                  {% if a.reminder_sent_at %}<div class="muted">wysłano: {{ a.reminder_sent_at.strftime("%Y-%m-%d %H:%M") }}</div>{% endif %}
                {% else %}-{% endif %}
              </td>
              <td>{{ a.status }}</td>
              <td class="no-print">
                <a href="{{ url_for('appointment_google', appointment_id=a.id) }}">Dodaj do Google</a>
                · <a class="danger" href="{{ url_for('appointment_cancel', appointment_id=a.id) }}" onclick="return confirm('Anulować rezerwację?')">Anuluj</a>
              </td>
            </tr>
            {% endfor %}
          </tbody>
        </table>
      </div>
    """, upcoming=upcoming, due=due, clients=clients, services=services, money=money)

    return render_template_string(BASE, body=body)


@app.post("/appointments/create")
@login_required
def appointment_create():
    client_id = int(request.form.get("client_id"))
    c = Client.query.get_or_404(client_id)

    try:
        scheduled_at = parse_dt(request.form.get("scheduled_at"))
        reminder_due_at_raw = (request.form.get("reminder_due_at") or "").strip()
        reminder_due_at = parse_dt(reminder_due_at_raw) if reminder_due_at_raw else None
    except ValueError as e:
        flash(str(e))
        return redirect(url_for("appointments"))

    service_id_raw = (request.form.get("service_id") or "").strip()
    service_id = int(service_id_raw) if service_id_raw.isdigit() else None
    service_obj = PriceZone.query.get(service_id) if service_id else None

    note = (request.form.get("note") or "").strip() or None
    dur_raw = (request.form.get("duration_min") or "").strip()
    duration_min = int(dur_raw) if dur_raw.isdigit() and int(dur_raw) > 0 else 60

    a = Appointment(
        client_id=c.id,
        scheduled_at=scheduled_at,
        reminder_due_at=reminder_due_at,
        channel=(request.form.get("channel") or "email"),
        note=note,
        duration_min=duration_min,
        service_id=(service_obj.id if service_obj else None),
        service_name=(service_obj.name if service_obj else None),
        status="scheduled"
    )
    db.session.add(a)
    db.session.commit()

    flash("Rezerwacja zapisana.")
    return redirect(url_for("appointments"))


@app.get("/appointments/<int:appointment_id>/google")
@login_required
def appointment_google(appointment_id: int):
    a = Appointment.query.get_or_404(appointment_id)
    start = a.scheduled_at
    end = a.scheduled_at + timedelta(minutes=int(a.duration_min or 60))
    title = f"Wizyta: {a.client.full_name}"
    svc = a.service_name or (a.service_ref.name if a.service_ref else "")
    details = f"Klient: {a.client.full_name}\nUsługa: {svc}\nNotatka: {a.note or ''}".strip()
    return redirect(google_calendar_template_url(title=title, details=details, start_dt=start, end_dt=end))


@app.get("/appointments/<int:appointment_id>/cancel")
@login_required
def appointment_cancel(appointment_id: int):
    a = Appointment.query.get_or_404(appointment_id)
    a.status = "cancelled"
    db.session.commit()
    flash("Rezerwacja anulowana.")
    return redirect(url_for("appointments"))


@app.get("/reminders/run")
@login_required
def reminders_run():
    now = datetime.utcnow()
    due = Appointment.query.filter(
        Appointment.status == "scheduled",
        Appointment.reminder_due_at != None,
        Appointment.reminder_sent_at == None,
        Appointment.reminder_due_at <= now
    ).all()

    sent = 0
    failed = 0

    for a in due:
        c = a.client
        if a.channel == "email":
            subject = "Przypomnienie o wizycie – Cuprum Beauty Lab"
            body = (
                f"Cześć {c.full_name},\n\n"
                f"Przypominamy o wizycie: {a.scheduled_at.strftime('%Y-%m-%d %H:%M')}.\n"
                f"{('Notatka: ' + a.note) if a.note else ''}\n\n"
                f"Pozdrawiamy!"
            )
            ok, _msg = send_email(c.email or "", subject, body)
            if ok:
                a.reminder_sent_at = now
                sent += 1
            else:
                failed += 1

    db.session.commit()
    flash(f"Przypomnienia: wysłano {sent}, niewysłane {failed} (brak SMTP/email).")
    return redirect(url_for("appointments"))


# ------------------------------------------------------------
# ADMIN (minimalnie)
# ------------------------------------------------------------

@app.get("/admin")
@login_required
@role_required("admin")
def admin_panel():
    users = User.query.order_by(User.created_at.desc()).all()
    zones = PriceZone.query.order_by(PriceZone.active.desc(), PriceZone.name.asc()).all()
    packages = Package.query.order_by(Package.active.desc(), Package.name.asc()).all()

    body = render_template_string("""
      <div class="card">
        <h3 style="margin-top:0">Użytkownicy</h3>

        <form class="row" method="post" action="{{ url_for('admin_user_create') }}">
          <div style="flex:1; min-width:220px;">
            <label>Login</label>
            <input name="username" required>
          </div>
          <div style="flex:1; min-width:220px;">
            <label>Hasło</label>
            <input name="password" required>
          </div>
          <div style="flex:1; min-width:200px;">
            <label>Rola</label>
            <select name="role">
              <option value="worker">worker</option>
              <option value="admin">admin</option>
            </select>
          </div>
          <div style="flex:0.6; min-width:160px; align-self:end;">
            <button class="btn" type="submit">Dodaj</button>
          </div>
        </form>

        <table style="margin-top:12px;">
          <thead><tr><th>Login</th><th>Rola</th></tr></thead>
          <tbody>
            {% for u in users %}
            <tr><td><b>{{ u.username }}</b></td><td>{{ u.role }}</td></tr>
            {% endfor %}
          </tbody>
        </table>
      </div>

      <div class="card">
        <h3 style="margin-top:0">Cennik usług</h3>
        <form class="row" method="post" action="{{ url_for('admin_zone_create') }}">
          <div style="flex:2; min-width:260px;">
            <label>Nazwa usługi</label>
            <input name="name" required placeholder="np. pachy">
          </div>
          <div style="flex:1; min-width:200px;">
            <label>Cena domyślna</label>
            <input name="default_price" type="number" step="0.01" value="0">
          </div>
          <div style="flex:0.6; min-width:160px; align-self:end;">
            <button class="btn" type="submit">Dodaj</button>
          </div>
        </form>

        <table style="margin-top:12px;">
          <thead><tr><th>Usługa</th><th>Cena</th><th>Aktywna</th></tr></thead>
          <tbody>
            {% for z in zones %}
            <tr>
              <td><b>{{ z.name }}</b></td>
              <td>{{ money(z.default_price) }}</td>
              <td>{{ 'tak' if z.active else 'nie' }}</td>
            </tr>
            {% endfor %}
          </tbody>
        </table>
      </div>

      <div class="card">
        <h3 style="margin-top:0">Pakiety</h3>
        <table>
          <thead><tr><th>Nazwa</th><th>Rabat</th><th>Aktywny</th></tr></thead>
          <tbody>
            {% for p in packages %}
            <tr>
              <td><b>{{ p.name }}</b></td>
              <td>{{ "%.1f"|format(p.discount_pct or 0.0) }}%</td>
              <td>{{ 'tak' if p.active else 'nie' }}</td>
            </tr>
            {% endfor %}
          </tbody>
        </table>
      </div>
    """, users=users, zones=zones, packages=packages, money=money)

    return render_template_string(BASE, body=body)


@app.post("/admin/users/create")
@login_required
@role_required("admin")
def admin_user_create():
    username = (request.form.get("username") or "").strip()
    password = request.form.get("password") or ""
    role = (request.form.get("role") or "worker").strip()
    if role not in ("admin", "worker"):
        role = "worker"
    if not username or not password:
        flash("Brak loginu lub hasła.")
        return redirect(url_for("admin_panel"))
    if User.query.filter_by(username=username).first():
        flash("Taki login już istnieje.")
        return redirect(url_for("admin_panel"))
    u = User(username=username, role=role)
    u.set_password(password)
    db.session.add(u)
    db.session.commit()
    flash("Użytkownik dodany.")
    return redirect(url_for("admin_panel"))


@app.post("/admin/zones/create")
@login_required
@role_required("admin")
def admin_zone_create():
    name = (request.form.get("name") or "").strip()
    price = float(request.form.get("default_price") or 0.0)
    if not name:
        flash("Brak nazwy usługi.")
        return redirect(url_for("admin_panel"))
    if PriceZone.query.filter_by(name=name).first():
        flash("Taka usługa już istnieje.")
        return redirect(url_for("admin_panel"))
    z = PriceZone(name=name, default_price=price, active=True)
    db.session.add(z)
    db.session.commit()
    flash("Usługa dodana.")
    return redirect(url_for("admin_panel"))


# ------------------------------------------------------------
# MAIN
# ------------------------------------------------------------

if __name__ == "__main__":
    app.run(debug=True)