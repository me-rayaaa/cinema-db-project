"""
Кинотеатр «Синема» — учебный проект по дисциплине «Базы данных».

Все обращения к базе данных — это явные SQL-команды (SELECT, INSERT, UPDATE,
DELETE, транзакции BEGIN/COMMIT/ROLLBACK). ORM не используется.
Каждый выполненный запрос показывается внизу страницы в блоке «SQL-запросы».

Запуск:
    pip install flask
    python app.py            # http://127.0.0.1:8000, создаст cinema.db при первом запуске
    python app.py --reset    # пересоздать базу с тестовыми данными
"""
import os
import sqlite3
import sys
import textwrap
import time
from datetime import date, datetime
from itertools import groupby
from pathlib import Path

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   session as cookie, url_for)

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("CINEMA_DB", BASE_DIR / "cinema.db"))
SCHEMA_SQL = BASE_DIR / "db" / "schema.sql"
SEED_SQL = BASE_DIR / "db" / "seed.sql"

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "cinema-dev-secret")


# =====================================================================
#  Работа с базой данных
# =====================================================================

def init_db(reset: bool = False) -> None:
    """Создаёт базу: выполняет schema.sql и seed.sql."""
    if DB_PATH.exists() and not reset:
        return
    con = sqlite3.connect(DB_PATH, isolation_level=None)
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA_SQL.read_text(encoding="utf-8"))
    con.executescript(SEED_SQL.read_text(encoding="utf-8"))
    con.close()
    print(f"База данных создана: {DB_PATH}")


def get_db() -> sqlite3.Connection:
    """Одно соединение на запрос. isolation_level=None — режим автокоммита,
    транзакции открываем сами командой BEGIN."""
    if "db" not in g:
        con = sqlite3.connect(DB_PATH, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        g.db = con
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def _log(sql: str, params, started: float) -> None:
    g.setdefault("sql_log", []).append({
        "sql": textwrap.dedent(sql).strip(),
        "params": list(params),
        "ms": round((time.perf_counter() - started) * 1000, 2),
    })


def query(sql: str, params=(), one: bool = False):
    """Выполнить SELECT и вернуть строки (или одну строку)."""
    started = time.perf_counter()
    rows = get_db().execute(sql, params).fetchall()
    _log(sql, params, started)
    if one:
        return rows[0] if rows else None
    return rows


def execute(sql: str, params=()) -> sqlite3.Cursor:
    """Выполнить изменяющую команду (INSERT / UPDATE / DELETE / BEGIN ...)."""
    started = time.perf_counter()
    cur = get_db().execute(sql, params)
    _log(sql, params, started)
    return cur


def rollback_if_needed() -> None:
    if get_db().in_transaction:
        execute("ROLLBACK")


def db_error_text(err: Exception) -> str:
    """Переводит ошибки ограничений БД в понятный пользователю текст."""
    msg = str(err)
    if "ux_tickets_active_seat" in msg or "tickets.session_id, tickets.seat_id" in msg:
        return "Одно из выбранных мест уже занято. Обновите схему зала и выберите другое."
    if "FOREIGN KEY" in msg:
        return "Нельзя удалить запись: на неё ссылаются другие данные (внешний ключ, ON DELETE RESTRICT)."
    if "CHECK constraint" in msg:
        return f"Данные не прошли проверку CHECK: {msg.split('failed:')[-1].strip()}"
    if "NOT NULL" in msg:
        return "Заполнены не все обязательные поля (или дата указана неверно)."
    if "UNIQUE" in msg:
        return f"Такое значение уже есть в базе (UNIQUE): {msg.split('failed:')[-1].strip()}"
    return msg  # сообщения из RAISE(ABORT, ...) в триггерах уже на русском


# Журнал SQL переживает redirect: перед перенаправлением сохраняем его в cookie
@app.after_request
def carry_sql_log(resp):
    if resp.status_code in (301, 302, 303) and g.get("sql_log"):
        carried = []
        for e in g.sql_log[-6:]:
            carried.append({**e, "sql": e["sql"][:600], "params": [str(p) for p in e["params"]]})
        cookie["carried_sql"] = carried
    return resp


@app.context_processor
def inject_helpers():
    def sql_log():
        return cookie.pop("carried_sql", []) + g.get("sql_log", [])
    return {"sql_log": sql_log}


MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля",
          "августа", "сентября", "октября", "ноября", "декабря"]
WEEKDAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]


@app.template_filter("ru_date")
def ru_date(value: str) -> str:
    d = date.fromisoformat(value[:10])
    return f"{d.day} {MONTHS[d.month - 1]}, {WEEKDAYS[d.weekday()]}"


MONTHS_SHORT = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]


@app.template_filter("wday")
def wday(value: str) -> str:
    d = date.fromisoformat(value[:10])
    if d == date.today():
        return "сегодня"
    if (d - date.today()).days == 1:
        return "завтра"
    return WEEKDAYS[d.weekday()]


@app.template_filter("dnum")
def dnum(value: str) -> int:
    return date.fromisoformat(value[:10]).day


@app.template_filter("mon")
def mon(value: str) -> str:
    return MONTHS_SHORT[date.fromisoformat(value[:10]).month - 1]


@app.template_filter("hm")
def hm(value: str) -> str:
    return value[11:16] if value else ""


@app.template_filter("rub")
def rub(value) -> str:
    return f"{int(round(value or 0)):,}".replace(",", " ") + " ₽"


@app.template_filter("cell")
def cell(value, null="—"):
    """Красивый вывод значения ячейки: NULL, целые числа без «.0»."""
    if value is None:
        return null
    if isinstance(value, float) and value.is_integer():
        return f"{int(value):,}".replace(",", " ")
    if isinstance(value, int) and abs(value) >= 10000:
        return f"{value:,}".replace(",", " ")
    return value


STATUS_RU = {"booked": "забронирован", "paid": "оплачен", "cancelled": "отменён"}
app.jinja_env.globals["STATUS_RU"] = STATUS_RU


# =====================================================================
#  Афиша
# =====================================================================

@app.get("/")
def index():
    dates = query("""
        SELECT DISTINCT date(start_time) AS day
        FROM sessions
        WHERE start_time > datetime('now', 'localtime')
        ORDER BY day
    """)
    genres = query("SELECT id, name FROM genres ORDER BY name")

    day = request.args.get("day") or (dates[0]["day"] if dates else None)
    genre = request.args.get("genre", "")
    search = request.args.get("q", "").strip()

    sql = """
        SELECT session_id, start_time, base_price, movie_id, title, genre,
               duration_min, age_rating, hall, total_seats, sold_seats,
               total_seats - sold_seats AS free_seats
        FROM v_session_info
        WHERE start_time > datetime('now', 'localtime')
    """
    params = []
    if day and day != "all":
        sql += "  AND date(start_time) = ?\n"
        params.append(day)
    if genre:
        sql += "  AND genre = ?\n"
        params.append(genre)
    if search:
        sql += "  AND title LIKE ?\n"
        params.append(f"%{search}%")
    sql += "ORDER BY title, start_time"
    rows = query(sql, params)

    movies = []
    for _, group in groupby(rows, key=lambda r: r["movie_id"]):
        group = list(group)
        movies.append({"info": group[0], "sessions": group})

    # Баннер: фильм с наибольшим числом проданных билетов на ближайшие сеансы
    hero = query("""
        SELECT m.id, m.title, m.description, m.duration_min, m.age_rating,
               m.release_year, g.name AS genre,
               SUM(v.sold_seats) AS sold
        FROM v_session_info v
        JOIN movies m ON m.id = v.movie_id
        JOIN genres g ON g.id = m.genre_id
        WHERE v.start_time > datetime('now', 'localtime')
        GROUP BY m.id, m.title, m.description, m.duration_min, m.age_rating, m.release_year, g.name
        ORDER BY sold DESC
        LIMIT 1
    """, one=True)
    hero_sessions = []
    if hero:
        hero_sessions = query("""
            SELECT session_id, start_time, hall
            FROM v_session_info
            WHERE movie_id = ? AND start_time > datetime('now', 'localtime')
              AND sold_seats < total_seats
            ORDER BY start_time
            LIMIT 4
        """, (hero["id"],))

    return render_template("index.html", movies=movies, dates=dates, genres=genres,
                           day=day, genre=genre, search=search,
                           hero=hero, hero_sessions=hero_sessions)


# =====================================================================
#  Сеанс: схема зала и бронирование
# =====================================================================

@app.get("/session/<int:sid>")
def session_page(sid):
    info = query("SELECT * FROM v_session_info WHERE session_id = ?", (sid,), one=True)
    if info is None:
        abort(404)
    movie = query("SELECT description, release_year FROM movies WHERE id = ?",
                  (info["movie_id"],), one=True)
    seats = query("""
        SELECT se.id, se.row_num, se.seat_num, se.seat_type,
               ROUND(s.base_price * CASE WHEN se.seat_type = 'vip' THEN 1.5 ELSE 1 END) AS price,
               CASE WHEN t.id IS NULL THEN 0 ELSE 1 END AS taken
        FROM sessions s
        JOIN seats se       ON se.hall_id = s.hall_id
        LEFT JOIN tickets t ON t.session_id = s.id
                           AND t.seat_id = se.id
                           AND t.status <> 'cancelled'
        WHERE s.id = ?
        ORDER BY se.row_num, se.seat_num
    """, (sid,))
    rows = [(r, list(items)) for r, items in groupby(seats, key=lambda s: s["row_num"])]
    is_past = info["start_time"] <= datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return render_template("session.html", info=info, movie=movie, rows=rows, is_past=is_past)


@app.post("/session/<int:sid>/book")
def book(sid):
    seat_ids = request.form.getlist("seat", type=int)
    full_name = request.form.get("full_name", "").strip()
    phone = request.form.get("phone", "").strip().replace(" ", "")
    email = request.form.get("email", "").strip() or None

    if not seat_ids:
        flash("Выберите хотя бы одно место.", "error")
        return redirect(url_for("session_page", sid=sid))
    if not full_name or not phone:
        flash("Укажите имя и телефон.", "error")
        return redirect(url_for("session_page", sid=sid))

    # Всё бронирование — одна транзакция: либо куплены все места, либо ни одного
    try:
        execute("BEGIN")
        execute("""
            INSERT INTO clients (full_name, phone, email)
            VALUES (?, ?, ?)
            ON CONFLICT(phone) DO UPDATE
                SET full_name = excluded.full_name,
                    email     = COALESCE(excluded.email, clients.email)
        """, (full_name, phone, email))
        client = query("SELECT id FROM clients WHERE phone = ?", (phone,), one=True)
        for seat_id in seat_ids:
            cur = execute("""
                INSERT INTO tickets (session_id, seat_id, client_id, price, status)
                SELECT s.id, se.id, ?,
                       ROUND(s.base_price * CASE WHEN se.seat_type = 'vip' THEN 1.5 ELSE 1 END),
                       'booked'
                FROM sessions s
                JOIN seats se ON se.id = ?
                WHERE s.id = ?
            """, (client["id"], seat_id, sid))
            if cur.rowcount != 1:
                raise sqlite3.IntegrityError("Сеанс или место не найдены")
        execute("COMMIT")
    except sqlite3.DatabaseError as err:
        rollback_if_needed()
        flash(db_error_text(err) + " Транзакция отменена (ROLLBACK).", "error")
        return redirect(url_for("session_page", sid=sid))

    flash(f"Готово! Забронировано мест: {len(seat_ids)}. Оплатить билеты можно ниже.", "ok")
    return redirect(url_for("my_tickets", phone=phone))


# =====================================================================
#  Мои билеты
# =====================================================================

@app.get("/tickets")
def my_tickets():
    phone = request.args.get("phone", "").strip().replace(" ", "")
    client, tickets, totals = None, [], None
    if phone:
        client = query("SELECT * FROM clients WHERE phone = ?", (phone,), one=True)
        tickets = query("""
            SELECT t.id, t.price, t.status, t.created_at,
                   v.title, v.start_time, v.hall,
                   se.row_num, se.seat_num, se.seat_type,
                   v.start_time > datetime('now', 'localtime') AS upcoming
            FROM tickets t
            JOIN clients c        ON c.id = t.client_id
            JOIN v_session_info v ON v.session_id = t.session_id
            JOIN seats se         ON se.id = t.seat_id
            WHERE c.phone = ?
            ORDER BY v.start_time, se.row_num, se.seat_num
        """, (phone,))
        totals = query("""
            SELECT COUNT(*)                                            AS active,
                   COALESCE(SUM(t.price), 0)                           AS total,
                   COALESCE(SUM(CASE WHEN t.status = 'booked' THEN t.price END), 0) AS to_pay
            FROM tickets t
            JOIN clients c ON c.id = t.client_id
            WHERE c.phone = ? AND t.status <> 'cancelled'
        """, (phone,), one=True)
    return render_template("tickets.html", phone=phone, client=client,
                           tickets=tickets, totals=totals)


@app.post("/tickets/<int:tid>/<action>")
def ticket_action(tid, action):
    phone = request.form.get("phone", "")
    if action == "pay":
        sql = """
            UPDATE tickets SET status = 'paid'
            WHERE id = ? AND status = 'booked'
              AND client_id = (SELECT id FROM clients WHERE phone = ?)
        """
        ok_text = "Билет оплачен."
    elif action == "cancel":
        sql = """
            UPDATE tickets SET status = 'cancelled'
            WHERE id = ? AND status IN ('booked', 'paid')
              AND client_id = (SELECT id FROM clients WHERE phone = ?)
        """
        ok_text = "Билет отменён, место снова свободно."
    else:
        abort(404)
    try:
        cur = execute(sql, (tid, phone))
        flash(ok_text if cur.rowcount else "Действие недоступно для этого билета.",
              "ok" if cur.rowcount else "error")
    except sqlite3.DatabaseError as err:
        flash(db_error_text(err), "error")
    return redirect(url_for("my_tickets", phone=phone))


@app.post("/tickets/pay-all")
def pay_all():
    phone = request.form.get("phone", "")
    cur = execute("""
        UPDATE tickets SET status = 'paid'
        WHERE status = 'booked'
          AND client_id = (SELECT id FROM clients WHERE phone = ?)
          AND session_id IN (SELECT id FROM sessions WHERE start_time > datetime('now', 'localtime'))
    """, (phone,))
    flash(f"Оплачено билетов: {cur.rowcount}.", "ok")
    return redirect(url_for("my_tickets", phone=phone))


# =====================================================================
#  Администрирование: фильмы (CRUD)
# =====================================================================

@app.get("/admin/movies")
def admin_movies():
    movies = query("""
        SELECT m.id, m.title, m.duration_min, m.age_rating, m.release_year,
               g.name AS genre,
               COUNT(s.id) AS sessions_count
        FROM movies m
        JOIN genres g        ON g.id = m.genre_id
        LEFT JOIN sessions s ON s.movie_id = m.id
        GROUP BY m.id, m.title, m.duration_min, m.age_rating, m.release_year, g.name
        ORDER BY m.title
    """)
    return render_template("admin_movies.html", movies=movies)


def _movie_form_values():
    f = request.form
    return (f.get("title", "").strip() or None, f.get("genre_id", type=int),
            f.get("duration_min", type=int), f.get("age_rating"),
            f.get("release_year", type=int), f.get("description", "").strip() or None)


@app.route("/admin/movies/new", methods=["GET", "POST"])
def movie_new():
    if request.method == "POST":
        try:
            execute("""
                INSERT INTO movies (title, genre_id, duration_min, age_rating, release_year, description)
                VALUES (?, ?, ?, ?, ?, ?)
            """, _movie_form_values())
            flash("Фильм добавлен.", "ok")
            return redirect(url_for("admin_movies"))
        except sqlite3.DatabaseError as err:
            flash(db_error_text(err), "error")
    genres = query("SELECT id, name FROM genres ORDER BY name")
    return render_template("movie_form.html", movie=request.form or None, genres=genres, is_new=True)


@app.route("/admin/movies/<int:mid>/edit", methods=["GET", "POST"])
def movie_edit(mid):
    if request.method == "POST":
        try:
            execute("""
                UPDATE movies
                SET title = ?, genre_id = ?, duration_min = ?, age_rating = ?,
                    release_year = ?, description = ?
                WHERE id = ?
            """, (*_movie_form_values(), mid))
            flash("Изменения сохранены.", "ok")
            return redirect(url_for("admin_movies"))
        except sqlite3.DatabaseError as err:
            flash(db_error_text(err), "error")
    movie = query("SELECT * FROM movies WHERE id = ?", (mid,), one=True)
    if movie is None:
        abort(404)
    genres = query("SELECT id, name FROM genres ORDER BY name")
    return render_template("movie_form.html", movie=request.form or movie, genres=genres,
                           is_new=False, mid=mid)


@app.post("/admin/movies/<int:mid>/delete")
def movie_delete(mid):
    try:
        execute("DELETE FROM movies WHERE id = ?", (mid,))
        flash("Фильм удалён.", "ok")
    except sqlite3.DatabaseError as err:
        flash(db_error_text(err) + " У фильма есть сеансы.", "error")
    return redirect(url_for("admin_movies"))


# =====================================================================
#  Администрирование: сеансы
# =====================================================================

@app.get("/admin/sessions")
def admin_sessions():
    sessions = query("""
        SELECT session_id, start_time, end_time, title, hall, base_price,
               sold_seats, total_seats
        FROM v_session_info
        WHERE start_time > datetime('now', 'localtime')
        ORDER BY start_time, hall
    """)
    movies = query("SELECT id, title, duration_min FROM movies ORDER BY title")
    halls = query("SELECT id, name, rows_count * seats_per_row AS capacity FROM halls ORDER BY id")
    return render_template("admin_sessions.html", sessions=sessions, movies=movies, halls=halls)


@app.post("/admin/sessions/new")
def session_new():
    f = request.form
    try:
        execute("""
            INSERT INTO sessions (movie_id, hall_id, start_time, base_price)
            VALUES (?, ?, datetime(?), ?)
        """, (f.get("movie_id", type=int), f.get("hall_id", type=int),
              f.get("start_time"), f.get("base_price", type=float)))
        flash("Сеанс добавлен.", "ok")
    except sqlite3.DatabaseError as err:
        flash(db_error_text(err), "error")
    return redirect(url_for("admin_sessions"))


@app.post("/admin/sessions/<int:sid>/delete")
def session_delete(sid):
    try:
        execute("DELETE FROM sessions WHERE id = ?", (sid,))
        flash("Сеанс удалён.", "ok")
    except sqlite3.DatabaseError as err:
        flash(db_error_text(err) + " На сеанс уже есть билеты.", "error")
    return redirect(url_for("admin_sessions"))


# =====================================================================
#  Отчёты
# =====================================================================

REPORTS = [
    ("Выручка по фильмам (представление v_movie_revenue)", """
        SELECT title AS "Фильм", genre AS "Жанр", sessions_count AS "Сеансов",
               tickets_sold AS "Билетов", revenue AS "Выручка, ₽"
        FROM v_movie_revenue
        ORDER BY revenue DESC
    """),
    ("Фильмы с выручкой выше средней (подзапрос)", """
        SELECT title AS "Фильм", revenue AS "Выручка, ₽",
               ROUND(revenue - (SELECT AVG(revenue) FROM v_movie_revenue)) AS "Выше среднего на, ₽"
        FROM v_movie_revenue
        WHERE revenue > (SELECT AVG(revenue) FROM v_movie_revenue)
        ORDER BY revenue DESC
    """),
    ("Продажи по жанрам (GROUP BY + HAVING)", """
        SELECT genre AS "Жанр", SUM(tickets_sold) AS "Билетов",
               SUM(revenue) AS "Выручка, ₽"
        FROM v_movie_revenue
        GROUP BY genre
        HAVING SUM(tickets_sold) > 0
        ORDER BY SUM(revenue) DESC
    """),
    ("Заполняемость залов (агрегатные функции)", """
        SELECT hall AS "Зал", COUNT(*) AS "Сеансов",
               SUM(sold_seats) AS "Продано мест", SUM(total_seats) AS "Всего мест",
               ROUND(100.0 * SUM(sold_seats) / SUM(total_seats), 1) AS "Заполняемость, %"
        FROM v_session_info
        GROUP BY hall_id, hall
        ORDER BY hall_id
    """),
    ("Топ-5 самых заполненных сеансов", """
        SELECT title AS "Фильм", start_time AS "Начало", hall AS "Зал",
               sold_seats || ' / ' || total_seats AS "Продано",
               ROUND(100.0 * sold_seats / total_seats) AS "%"
        FROM v_session_info
        ORDER BY 1.0 * sold_seats / total_seats DESC
        LIMIT 5
    """),
    ("Рейтинг клиентов (оконная функция RANK)", """
        SELECT RANK() OVER (ORDER BY SUM(t.price) DESC) AS "Место",
               c.full_name AS "Клиент", c.phone AS "Телефон",
               COUNT(t.id) AS "Билетов", SUM(t.price) AS "Потрачено, ₽"
        FROM clients c
        JOIN tickets t ON t.client_id = c.id AND t.status <> 'cancelled'
        GROUP BY c.id, c.full_name, c.phone
        ORDER BY "Место"
        LIMIT 10
    """),
    ("Билеты по статусам", """
        SELECT CASE status WHEN 'booked' THEN 'забронирован'
                           WHEN 'paid' THEN 'оплачен'
                           ELSE 'отменён' END AS "Статус",
               COUNT(*) AS "Количество", SUM(price) AS "Сумма, ₽"
        FROM tickets
        GROUP BY status
    """),
    ("Последние изменения билетов (журнал, заполняется триггерами)", """
        SELECT l.changed_at AS "Когда", l.ticket_id AS "Билет №",
               COALESCE(l.old_status, '—') AS "Было", l.new_status AS "Стало",
               c.full_name AS "Клиент"
        FROM ticket_log l
        JOIN tickets t ON t.id = l.ticket_id
        JOIN clients c ON c.id = t.client_id
        ORDER BY l.id DESC
        LIMIT 10
    """),
]


@app.get("/reports")
def reports():
    results = []
    for title, sql in REPORTS:
        rows = query(sql)
        cols = rows[0].keys() if rows else []
        results.append({"title": title, "sql": textwrap.dedent(sql).strip(),
                        "cols": cols, "rows": rows})
    return render_template("reports.html", results=results)


# =====================================================================
#  SQL-консоль (только чтение)
# =====================================================================

EXAMPLES = [
    ("Все фильмы", "SELECT * FROM movies;"),
    ("Сеансы на завтра",
     "SELECT title, start_time, hall, sold_seats, total_seats\nFROM v_session_info\n"
     "WHERE date(start_time) = date('now', 'localtime', '+1 day')\nORDER BY start_time;"),
    ("Свободные VIP-места",
     "SELECT v.title, v.start_time, COUNT(*) AS free_vip\nFROM v_session_info v\n"
     "JOIN seats se ON se.hall_id = v.hall_id AND se.seat_type = 'vip'\n"
     "WHERE NOT EXISTS (\n  SELECT 1 FROM tickets t\n  WHERE t.session_id = v.session_id AND t.seat_id = se.id\n"
     "    AND t.status <> 'cancelled')\nGROUP BY v.session_id\nORDER BY free_vip DESC\nLIMIT 10;"),
    ("Клиенты без билетов",
     "SELECT c.*\nFROM clients c\nLEFT JOIN tickets t ON t.client_id = c.id\nWHERE t.id IS NULL;"),
    ("Структура БД", "SELECT type, name, tbl_name\nFROM sqlite_master\nWHERE name NOT LIKE 'sqlite_%'\nORDER BY type, name;"),
]


@app.route("/sql", methods=["GET", "POST"])
def sql_console():
    sql = request.form.get("sql", EXAMPLES[0][1])
    cols, rows, error = [], [], None
    if request.method == "POST":
        first_word = sql.strip().split(None, 1)[0].upper() if sql.strip() else ""
        if first_word not in ("SELECT", "WITH"):
            error = "В консоли разрешены только запросы на чтение (SELECT / WITH)."
        else:
            # Отдельное соединение в режиме только для чтения: изменить данные невозможно
            ro = sqlite3.connect(DB_PATH.as_uri() + "?mode=ro", uri=True)
            try:
                started = time.perf_counter()
                cur = ro.execute(sql)
                rows = cur.fetchmany(300)
                cols = [d[0] for d in cur.description or []]
                _log(sql, (), started)
            except sqlite3.Error as err:
                error = str(err)
            finally:
                ro.close()
    return render_template("sql.html", sql=sql, cols=cols, rows=rows, error=error,
                           examples=EXAMPLES)


@app.errorhandler(404)
def not_found(_e):
    return render_template("404.html"), 404


@app.cli.command("init-db")
def init_db_command():
    """flask --app app init-db — пересоздать базу данных."""
    init_db(reset=True)


if __name__ == "__main__":
    init_db(reset="--reset" in sys.argv)
    # Порт 8000: на macOS порт 5000 занят AirPlay. Другой порт: PORT=8080 python app.py
    port = int(os.environ.get("PORT", 8000))
    print(f"Откройте в браузере: http://127.0.0.1:{port}")
    app.run(debug=True, port=port)
