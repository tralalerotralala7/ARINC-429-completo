import math
import os
import re
import sqlite3
from pathlib import Path

from flask import Flask, abort, flash, g, redirect, render_template_string, request, url_for
from markupsafe import Markup

try:
    import numpy as np
except ImportError:
    np = None

try:
    import serial
except ImportError:
    serial = None

try:
    import sounddevice as sd
except ImportError:
    sd = None


app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("FLASK_SECRET_KEY", os.urandom(32))
DATABASE = Path(os.environ.get("DATABASE_PATH", Path(__file__).with_name("arinc429.db")))

BASE_TEMPLATE = """
<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{{ title }} - ARINC 429</title>
  <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css" rel="stylesheet">
</head>
<body class="bg-light">
  <nav class="navbar navbar-expand-lg navbar-dark bg-primary">
    <div class="container">
      <a class="navbar-brand" href="{{ url_for('index') }}">ARINC 429</a>
      <div class="navbar-nav">
        <a class="nav-link" href="{{ url_for('instruments') }}">Instrumentos</a>
        <a class="nav-link" href="{{ url_for('shipments') }}">Envíos</a>
        <a class="nav-link" href="{{ url_for('new_shipment') }}">Nuevo envío</a>
      </div>
    </div>
  </nav>
  <main class="container py-4">
    {% with messages = get_flashed_messages(with_categories=true) %}
      {% for category, message in messages %}
        <div class="alert alert-{{ category }} alert-dismissible fade show" role="alert">
          {{ message }}<button type="button" class="btn-close" data-bs-dismiss="alert"></button>
        </div>
      {% endfor %}
    {% endwith %}
    {{ body }}
  </main>
  <script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/js/bootstrap.bundle.min.js"></script>
</body>
</html>
"""

INSTRUMENT_FORM = """
<h1 class="h3 mb-3">{{ heading }}</h1>
<form method="post" class="card card-body">
  <div class="mb-3">
    <label class="form-label" for="nombre">Nombre</label>
    <input class="form-control" id="nombre" name="nombre" required maxlength="100" value="{{ instrument.nombre if instrument else '' }}">
  </div>
  <div class="mb-3">
    <label class="form-label" for="label_octal">Label (octal)</label>
    <input class="form-control" id="label_octal" name="label_octal" required pattern="[0-7]{1,3}" value="{{ instrument.label_octal if instrument else '' }}" placeholder="203">
    <div class="form-text">De 0 a 377 en octal (8 bits).</div>
  </div>
  <div class="row">
    <div class="col-md-6 mb-3"><label class="form-label" for="minimo">Mínimo</label>
      <input class="form-control" id="minimo" name="minimo" type="number" step="any" required value="{{ instrument.minimo if instrument else '' }}"></div>
    <div class="col-md-6 mb-3"><label class="form-label" for="maximo">Máximo</label>
      <input class="form-control" id="maximo" name="maximo" type="number" step="any" required value="{{ instrument.maximo if instrument else '' }}"></div>
  </div>
  <div><button class="btn btn-primary" type="submit">Guardar</button>
    <a class="btn btn-outline-secondary" href="{{ url_for('instruments') }}">Cancelar</a></div>
</form>
"""

SHIPMENT_FORM = """
<h1 class="h3 mb-3">{{ heading }}</h1>
{% if not instruments %}
  <div class="alert alert-warning">Primero debe crear un instrumento.</div>
  <a class="btn btn-primary" href="{{ url_for('new_instrument') }}">Crear instrumento</a>
{% else %}
<form method="post" class="card card-body">
  <div class="mb-3"><label class="form-label" for="instrument_id">Instrumento</label>
    <select class="form-select" id="instrument_id" name="instrument_id" required>
      {% for item in instruments %}
        <option value="{{ item.id }}" {% if shipment and shipment.instrument_id == item.id %}selected{% endif %}>
          {{ item.nombre }} ({{ item.minimo }} a {{ item.maximo }})
        </option>
      {% endfor %}
    </select></div>
  <div class="mb-3"><label class="form-label" for="valor">Valor</label>
    <input class="form-control" id="valor" name="valor" type="number" step="any" required value="{{ shipment.valor if shipment else '' }}">
    <div class="form-text">Se valida en el servidor contra el mínimo y el máximo inclusivos del instrumento.</div></div>
  <div><button class="btn btn-primary" type="submit">Guardar envío</button>
    <a class="btn btn-outline-secondary" href="{{ url_for('shipments') }}">Cancelar</a></div>
</form>
{% endif %}
"""

INSTRUMENT_LIST = """
<div class="d-flex justify-content-between align-items-center mb-3">
  <h1 class="h3 mb-0">Instrumentos</h1>
  <a class="btn btn-primary" href="{{ url_for('new_instrument') }}">Agregar instrumento</a>
</div>
<div class="table-responsive"><table class="table table-striped align-middle bg-white">
  <thead><tr><th>Nombre</th><th>Label octal</th><th>Mínimo</th><th>Máximo</th><th></th></tr></thead>
  <tbody>{% for item in instruments %}
    <tr><td>{{ item.nombre }}</td><td>{{ item.label_octal }}</td><td>{{ item.minimo }}</td><td>{{ item.maximo }}</td>
      <td class="text-nowrap">
        <a class="btn btn-sm btn-outline-primary" href="{{ url_for('edit_instrument', instrument_id=item.id) }}">Editar</a>
        <form class="d-inline" method="post" action="{{ url_for('delete_instrument', instrument_id=item.id) }}">
          <button class="btn btn-sm btn-outline-danger" type="submit">Eliminar</button>
        </form></td></tr>
  {% else %}<tr><td colspan="5" class="text-center">No hay instrumentos registrados.</td></tr>{% endfor %}</tbody>
</table></div>
"""

SHIPMENT_LIST = """
<div class="d-flex justify-content-between align-items-center mb-3">
  <h1 class="h3 mb-0">Envíos</h1>
  <a class="btn btn-primary" href="{{ url_for('new_shipment') }}">Nuevo envío</a>
</div>
{% for shipment in shipments %}
<section class="card mb-3">
  <div class="card-body">
    <div class="d-flex flex-wrap justify-content-between gap-2">
      <div><h2 class="h5">{{ shipment.nombre }} — valor {{ shipment.valor }}</h2>
        <div class="text-muted">Rango: {{ shipment.minimo }} a {{ shipment.maximo }} · Label octal: {{ shipment.label_octal }}</div></div>
      <div class="text-nowrap">
        <a class="btn btn-sm btn-outline-primary" href="{{ url_for('edit_shipment', shipment_id=shipment.id) }}">Editar</a>
        <form class="d-inline" method="post" action="{{ url_for('delete_shipment', shipment_id=shipment.id) }}">
          <button class="btn btn-sm btn-outline-danger" type="submit">Eliminar</button>
        </form></div>
    </div>
    <dl class="row mt-3 mb-2">
      <dt class="col-sm-2">Binario (32 bits)</dt><dd class="col-sm-10"><code class="text-break">{{ shipment.binary }}</code></dd>
      <dt class="col-sm-2">Hexadecimal</dt><dd class="col-sm-10"><code>{{ shipment.hexadecimal }}</code></dd>
    </dl>
    <div class="row g-2 align-items-end">
      <form class="col-md-6" method="post" action="{{ url_for('send_serial', shipment_id=shipment.id) }}">
        <label class="form-label" for="port-{{ shipment.id }}">Puerto serial (COM)</label>
        <div class="input-group"><input class="form-control" id="port-{{ shipment.id }}" name="port" value="{{ serial_port }}" placeholder="COM3" required>
          <button class="btn btn-outline-secondary" type="submit">Enviar 4 bytes</button></div>
      </form>
      <form class="col-md-6" method="post" action="{{ url_for('send_audio', shipment_id=shipment.id) }}">
        <button class="btn btn-outline-secondary" type="submit">Reproducir audio</button>
        <span class="form-text ms-2">440 Hz, 0,5 s; amplitud relativa {{ '%.3f'|format(shipment.amplitude) }}</span>
      </form>
    </div>
  </div>
</section>
{% else %}
<div class="alert alert-info">Todavía no hay envíos.</div>
{% endfor %}
"""


def render_page(title, template, **context):
    body = Markup(render_template_string(template, **context))
    return render_template_string(BASE_TEMPLATE, title=title, body=body)


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    db = get_db()
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS instruments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL,
            label_octal TEXT NOT NULL,
            minimo REAL NOT NULL,
            maximo REAL NOT NULL CHECK (maximo > minimo)
        );
        CREATE TABLE IF NOT EXISTS shipments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            instrument_id INTEGER NOT NULL REFERENCES instruments(id) ON DELETE RESTRICT,
            valor REAL NOT NULL,
            word INTEGER NOT NULL
        );
        """
    )
    db.commit()


def validate_instrument_form():
    nombre = request.form.get("nombre", "").strip()
    label_octal = request.form.get("label_octal", "").strip()
    if not nombre:
        raise ValueError("El nombre del instrumento es obligatorio.")
    if not re.fullmatch(r"[0-7]{1,3}", label_octal):
        raise ValueError("El label debe tener entre 1 y 3 dígitos octales (0–7).")
    if int(label_octal, 8) > 0o377:
        raise ValueError("El label octal no puede superar 377.")
    try:
        minimo = float(request.form.get("minimo", ""))
        maximo = float(request.form.get("maximo", ""))
    except ValueError:
        raise ValueError("Mínimo y máximo deben ser números válidos.") from None
    if not math.isfinite(minimo) or not math.isfinite(maximo):
        raise ValueError("Mínimo y máximo deben ser valores finitos.")
    if minimo >= maximo:
        raise ValueError("El mínimo debe ser menor que el máximo.")
    return nombre, label_octal, minimo, maximo


def encode_arinc429(instrument, value):
    """Return a 32-bit ARINC word; numeric data is linearly scaled to the range."""
    minimum, maximum = instrument["minimo"], instrument["maximo"]
    ratio = (value - minimum) / (maximum - minimum)

    if minimum >= 0:
        data = round(ratio * ((1 << 18) - 1))
    else:
        signed_value = round(-(1 << 18) + ratio * ((1 << 19) - 1))
        data = signed_value & ((1 << 19) - 1)

    label = int(instrument["label_octal"], 8)
    reversed_label = int(f"{label:08b}"[::-1], 2)
    word = reversed_label | (data << 10) | (0b11 << 29)
    if word.bit_count() % 2 == 0:
        word |= 1 << 31
    return word


def get_instrument(instrument_id):
    instrument = get_db().execute(
        "SELECT * FROM instruments WHERE id = ?", (instrument_id,)
    ).fetchone()
    if instrument is None:
        abort(404)
    return instrument


def parse_shipment_form():
    try:
        instrument_id = int(request.form.get("instrument_id", ""))
        value = float(request.form.get("valor", ""))
    except ValueError:
        raise ValueError("Seleccione un instrumento e ingrese un valor numérico.") from None
    if not math.isfinite(value):
        raise ValueError("El valor debe ser finito.")
    instrument = get_db().execute(
        "SELECT * FROM instruments WHERE id = ?", (instrument_id,)
    ).fetchone()
    if instrument is None:
        raise ValueError("El instrumento seleccionado no existe.")
    if not instrument["minimo"] <= value <= instrument["maximo"]:
        raise ValueError(
            f"Valor fuera de rango: debe estar entre {instrument['minimo']} y {instrument['maximo']}."
        )
    return instrument, value


def shipment_rows():
    rows = get_db().execute(
        """SELECT s.id, s.instrument_id, s.valor, s.word, i.nombre, i.label_octal,
                  i.minimo, i.maximo
           FROM shipments s JOIN instruments i ON i.id = s.instrument_id
           ORDER BY s.id DESC"""
    ).fetchall()
    return [
        {
            **dict(row),
            "binary": f"{row['word']:032b}",
            "hexadecimal": f"0x{row['word']:08X}",
            "amplitude": min(
                1.0,
                max(0.0, (row["valor"] - row["minimo"]) / (row["maximo"] - row["minimo"])),
            ),
        }
        for row in rows
    ]


@app.route("/")
def index():
    return render_page(
        "Inicio",
        """
        <div class="p-4 p-md-5 mb-4 bg-white rounded-3 shadow-sm">
          <h1 class="display-6">Gestión de palabras ARINC 429</h1>
          <p class="lead">Administre instrumentos, valide valores y genere palabras de 32 bits.</p>
          <a class="btn btn-primary" href="{{ url_for('new_shipment') }}">Crear un envío</a>
          <a class="btn btn-outline-primary" href="{{ url_for('instruments') }}">Ver instrumentos</a>
        </div>
        <p>Las salidas serial y de audio dependen del hardware disponible. En audio, la amplitud se normaliza al rango del instrumento; el voltaje físico depende de la tarjeta y no se calibra.</p>
        """,
    )


@app.route("/instruments")
def instruments():
    rows = get_db().execute("SELECT * FROM instruments ORDER BY nombre").fetchall()
    return render_page("Instrumentos", INSTRUMENT_LIST, instruments=rows)


@app.route("/instruments/new", methods=["GET", "POST"])
def new_instrument():
    if request.method == "POST":
        try:
            values = validate_instrument_form()
        except ValueError as error:
            flash(str(error), "danger")
        else:
            db = get_db()
            db.execute(
                "INSERT INTO instruments (nombre, label_octal, minimo, maximo) VALUES (?, ?, ?, ?)",
                values,
            )
            db.commit()
            flash("Instrumento creado.", "success")
            return redirect(url_for("instruments"))
    return render_page("Nuevo instrumento", INSTRUMENT_FORM, heading="Nuevo instrumento", instrument=None)


@app.route("/instruments/<int:instrument_id>/edit", methods=["GET", "POST"])
def edit_instrument(instrument_id):
    instrument = get_instrument(instrument_id)
    if request.method == "POST":
        try:
            values = validate_instrument_form()
        except ValueError as error:
            flash(str(error), "danger")
        else:
            db = get_db()
            db.execute(
                "UPDATE instruments SET nombre=?, label_octal=?, minimo=?, maximo=? WHERE id=?",
                (*values, instrument_id),
            )
            db.commit()
            flash("Instrumento actualizado. Los envíos anteriores conservan su palabra codificada.", "success")
            return redirect(url_for("instruments"))
    return render_page("Editar instrumento", INSTRUMENT_FORM, heading="Editar instrumento", instrument=instrument)


@app.post("/instruments/<int:instrument_id>/delete")
def delete_instrument(instrument_id):
    db = get_db()
    try:
        cursor = db.execute("DELETE FROM instruments WHERE id = ?", (instrument_id,))
        if cursor.rowcount == 0:
            abort(404)
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        flash("No se puede eliminar: el instrumento tiene envíos asociados.", "danger")
    else:
        flash("Instrumento eliminado.", "success")
    return redirect(url_for("instruments"))


@app.route("/shipments")
def shipments():
    return render_page("Envíos", SHIPMENT_LIST, shipments=shipment_rows(), serial_port=os.environ.get("ARINC_SERIAL_PORT", "COM3"))


@app.route("/shipments/new", methods=["GET", "POST"])
def new_shipment():
    instruments = get_db().execute("SELECT * FROM instruments ORDER BY nombre").fetchall()
    if request.method == "POST":
        try:
            instrument, value = parse_shipment_form()
        except ValueError as error:
            flash(str(error), "danger")
        else:
            word = encode_arinc429(instrument, value)
            db = get_db()
            db.execute(
                "INSERT INTO shipments (instrument_id, valor, word) VALUES (?, ?, ?)",
                (instrument["id"], value, word),
            )
            db.commit()
            flash(f"Envío guardado: 0x{word:08X}.", "success")
            return redirect(url_for("shipments"))
    return render_page("Nuevo envío", SHIPMENT_FORM, heading="Nuevo envío", instruments=instruments, shipment=None)


@app.route("/shipments/<int:shipment_id>/edit", methods=["GET", "POST"])
def edit_shipment(shipment_id):
    db = get_db()
    shipment = db.execute("SELECT * FROM shipments WHERE id = ?", (shipment_id,)).fetchone()
    if shipment is None:
        abort(404)
    instruments = db.execute("SELECT * FROM instruments ORDER BY nombre").fetchall()
    if request.method == "POST":
        try:
            instrument, value = parse_shipment_form()
        except ValueError as error:
            flash(str(error), "danger")
        else:
            word = encode_arinc429(instrument, value)
            db.execute(
                "UPDATE shipments SET instrument_id=?, valor=?, word=? WHERE id=?",
                (instrument["id"], value, word, shipment_id),
            )
            db.commit()
            flash(f"Envío actualizado: 0x{word:08X}.", "success")
            return redirect(url_for("shipments"))
    return render_page("Editar envío", SHIPMENT_FORM, heading="Editar envío", instruments=instruments, shipment=shipment)


@app.post("/shipments/<int:shipment_id>/delete")
def delete_shipment(shipment_id):
    db = get_db()
    cursor = db.execute("DELETE FROM shipments WHERE id = ?", (shipment_id,))
    if cursor.rowcount == 0:
        abort(404)
    db.commit()
    flash("Envío eliminado.", "success")
    return redirect(url_for("shipments"))


def load_shipment(shipment_id):
    row = get_db().execute(
        """SELECT s.id, s.valor, s.word, i.minimo, i.maximo
           FROM shipments s JOIN instruments i ON i.id=s.instrument_id WHERE s.id=?""",
        (shipment_id,),
    ).fetchone()
    if row is None:
        abort(404)
    return row


@app.post("/shipments/<int:shipment_id>/serial")
def send_serial(shipment_id):
    shipment = load_shipment(shipment_id)
    port = request.form.get("port", "").strip()
    if not port:
        flash("Indique un puerto serial, por ejemplo COM3.", "danger")
        return redirect(url_for("shipments"))
    if serial is None:
        flash("pyserial no está instalado; envío simulado. Palabra: 0x%08X." % shipment["word"], "warning")
        return redirect(url_for("shipments"))
    try:
        with serial.Serial(port, baudrate=100000, timeout=1) as connection:
            connection.write(shipment["word"].to_bytes(4, byteorder="little"))
    except (serial.SerialException, OSError) as error:
        flash(f"No se pudo usar {port} ({error}); envío simulado. Palabra: 0x{shipment['word']:08X}.", "warning")
    else:
        flash(f"Palabra 0x{shipment['word']:08X} enviada por {port} (4 bytes, orden little-endian).", "success")
    return redirect(url_for("shipments"))


@app.post("/shipments/<int:shipment_id>/audio")
def send_audio(shipment_id):
    shipment = load_shipment(shipment_id)
    amplitude = min(
        1.0,
        max(0.0, (shipment["valor"] - shipment["minimo"]) / (shipment["maximo"] - shipment["minimo"])),
    )
    if np is None or sd is None:
        flash(f"numpy o sounddevice no está instalado; audio simulado (amplitud {amplitude:.3f}).", "warning")
        return redirect(url_for("shipments"))
    sample_rate = 44100
    samples = np.arange(int(sample_rate * 0.5), dtype=np.float32) / sample_rate
    waveform = (amplitude * np.sin(2 * np.pi * 440 * samples)).astype(np.float32)
    try:
        sd.play(waveform, samplerate=sample_rate, blocking=False)
    except (sd.PortAudioError, OSError) as error:
        flash(f"No se pudo reproducir audio ({error}); salida simulada (amplitud {amplitude:.3f}).", "warning")
    else:
        flash(f"Tono de 440 Hz reproducido por 0,5 s con amplitud relativa {amplitude:.3f}.", "success")
    return redirect(url_for("shipments"))


with app.app_context():
    init_db()


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
