-- =====================================================================
--  Кинотеатр «Синема» — схема базы данных (SQLite)
--  Учебный проект по дисциплине «Базы данных»
-- =====================================================================
PRAGMA foreign_keys = ON;

-- Удаляем объекты в обратном порядке зависимостей (для пересоздания БД)
DROP VIEW  IF EXISTS v_movie_revenue;
DROP VIEW  IF EXISTS v_session_info;
DROP TABLE IF EXISTS ticket_log;
DROP TABLE IF EXISTS tickets;
DROP TABLE IF EXISTS clients;
DROP TABLE IF EXISTS sessions;
DROP TABLE IF EXISTS seats;
DROP TABLE IF EXISTS halls;
DROP TABLE IF EXISTS movies;
DROP TABLE IF EXISTS genres;

-- ---------------------------------------------------------------------
--  ТАБЛИЦЫ
-- ---------------------------------------------------------------------

-- Жанры фильмов (справочник)
CREATE TABLE genres (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    name  TEXT    NOT NULL UNIQUE
);

-- Фильмы
CREATE TABLE movies (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    title         TEXT    NOT NULL,
    genre_id      INTEGER NOT NULL REFERENCES genres(id) ON DELETE RESTRICT,
    duration_min  INTEGER NOT NULL CHECK (duration_min BETWEEN 30 AND 300),
    age_rating    TEXT    NOT NULL CHECK (age_rating IN ('0+', '6+', '12+', '16+', '18+')),
    release_year  INTEGER CHECK (release_year BETWEEN 1895 AND 2100),
    description   TEXT
);

-- Залы
CREATE TABLE halls (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    name           TEXT    NOT NULL UNIQUE,
    rows_count     INTEGER NOT NULL CHECK (rows_count > 0),
    seats_per_row  INTEGER NOT NULL CHECK (seats_per_row > 0)
);

-- Места в залах
CREATE TABLE seats (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    hall_id    INTEGER NOT NULL REFERENCES halls(id) ON DELETE CASCADE,
    row_num    INTEGER NOT NULL CHECK (row_num > 0),
    seat_num   INTEGER NOT NULL CHECK (seat_num > 0),
    seat_type  TEXT    NOT NULL DEFAULT 'standard' CHECK (seat_type IN ('standard', 'vip')),
    UNIQUE (hall_id, row_num, seat_num)          -- в зале не может быть двух одинаковых мест
);

-- Сеансы (какой фильм, в каком зале, когда и почём)
CREATE TABLE sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    movie_id    INTEGER NOT NULL REFERENCES movies(id) ON DELETE RESTRICT,
    hall_id     INTEGER NOT NULL REFERENCES halls(id)  ON DELETE RESTRICT,
    start_time  TEXT    NOT NULL,                -- формат 'YYYY-MM-DD HH:MM:SS'
    base_price  REAL    NOT NULL CHECK (base_price > 0)
);

-- Клиенты
CREATE TABLE clients (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name   TEXT NOT NULL,
    phone       TEXT NOT NULL UNIQUE,
    email       TEXT CHECK (email IS NULL OR email LIKE '%_@_%'),
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- Билеты
CREATE TABLE tickets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER NOT NULL REFERENCES sessions(id) ON DELETE RESTRICT,
    seat_id     INTEGER NOT NULL REFERENCES seats(id)    ON DELETE RESTRICT,
    client_id   INTEGER NOT NULL REFERENCES clients(id)  ON DELETE RESTRICT,
    price       REAL    NOT NULL CHECK (price >= 0),
    status      TEXT    NOT NULL DEFAULT 'booked' CHECK (status IN ('booked', 'paid', 'cancelled')),
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- Журнал изменений статусов билетов (заполняется триггерами)
CREATE TABLE ticket_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id   INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    old_status  TEXT,
    new_status  TEXT NOT NULL,
    changed_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- ---------------------------------------------------------------------
--  ИНДЕКСЫ
-- ---------------------------------------------------------------------

-- Главное правило кинотеатра: на одно место на один сеанс — только один
-- действующий билет. Частичный уникальный индекс не учитывает отменённые билеты,
-- поэтому после отмены место снова можно купить.
CREATE UNIQUE INDEX ux_tickets_active_seat ON tickets(session_id, seat_id)
    WHERE status <> 'cancelled';

CREATE INDEX ix_sessions_start   ON sessions(start_time);
CREATE INDEX ix_sessions_movie   ON sessions(movie_id);
CREATE INDEX ix_sessions_hall    ON sessions(hall_id, start_time);
CREATE INDEX ix_tickets_client   ON tickets(client_id);
CREATE INDEX ix_movies_title     ON movies(title);

-- ---------------------------------------------------------------------
--  ТРИГГЕРЫ
-- ---------------------------------------------------------------------

-- 1. Место должно находиться в том же зале, где идёт сеанс
CREATE TRIGGER trg_ticket_seat_in_hall
BEFORE INSERT ON tickets
WHEN (SELECT hall_id FROM seats WHERE id = NEW.seat_id)
     IS NOT (SELECT hall_id FROM sessions WHERE id = NEW.session_id)
BEGIN
    SELECT RAISE(ABORT, 'Место не относится к залу этого сеанса');
END;

-- 2. Нельзя купить билет на сеанс, который уже начался
CREATE TRIGGER trg_ticket_not_past
BEFORE INSERT ON tickets
WHEN (SELECT start_time FROM sessions WHERE id = NEW.session_id) <= datetime('now', 'localtime')
BEGIN
    SELECT RAISE(ABORT, 'Нельзя купить билет на уже начавшийся сеанс');
END;

-- 3. Отменённый билет нельзя «оживить»
CREATE TRIGGER trg_ticket_no_restore
BEFORE UPDATE OF status ON tickets
WHEN OLD.status = 'cancelled' AND NEW.status <> 'cancelled'
BEGIN
    SELECT RAISE(ABORT, 'Отменённый билет нельзя восстановить');
END;

-- 4. Журналирование: создание билета
CREATE TRIGGER trg_ticket_insert_log
AFTER INSERT ON tickets
BEGIN
    INSERT INTO ticket_log (ticket_id, old_status, new_status)
    VALUES (NEW.id, NULL, NEW.status);
END;

-- 5. Журналирование: смена статуса билета
CREATE TRIGGER trg_ticket_status_log
AFTER UPDATE OF status ON tickets
WHEN OLD.status IS NOT NEW.status
BEGIN
    INSERT INTO ticket_log (ticket_id, old_status, new_status)
    VALUES (NEW.id, OLD.status, NEW.status);
END;

-- 6. Сеансы в одном зале не должны пересекаться по времени
--    (длительность фильма + 15 минут на уборку зала)
CREATE TRIGGER trg_session_no_overlap
BEFORE INSERT ON sessions
WHEN EXISTS (
    SELECT 1
    FROM sessions s
    JOIN movies m ON m.id = s.movie_id
    WHERE s.hall_id = NEW.hall_id
      AND datetime(NEW.start_time) <
          datetime(s.start_time, '+' || (m.duration_min + 15) || ' minutes')
      AND datetime(s.start_time) <
          datetime(NEW.start_time, '+' || ((SELECT duration_min FROM movies WHERE id = NEW.movie_id) + 15) || ' minutes')
)
BEGIN
    SELECT RAISE(ABORT, 'В этом зале в это время уже идёт другой сеанс (с учётом 15 минут на уборку)');
END;

-- 7. Нельзя создать сеанс в прошлом
CREATE TRIGGER trg_session_not_past
BEFORE INSERT ON sessions
WHEN datetime(NEW.start_time) <= datetime('now', 'localtime')
BEGIN
    SELECT RAISE(ABORT, 'Нельзя создать сеанс в прошлом');
END;

-- ---------------------------------------------------------------------
--  ПРЕДСТАВЛЕНИЯ (VIEW)
-- ---------------------------------------------------------------------

-- Полная информация о сеансе: фильм, жанр, зал, время окончания, заполненность
CREATE VIEW v_session_info AS
SELECT
    s.id              AS session_id,
    s.start_time,
    datetime(s.start_time, '+' || m.duration_min || ' minutes') AS end_time,
    s.base_price,
    m.id              AS movie_id,
    m.title,
    m.duration_min,
    m.age_rating,
    g.name            AS genre,
    h.id              AS hall_id,
    h.name            AS hall,
    (SELECT COUNT(*) FROM seats se WHERE se.hall_id = h.id)                      AS total_seats,
    (SELECT COUNT(*) FROM tickets t WHERE t.session_id = s.id
                                      AND t.status <> 'cancelled')               AS sold_seats
FROM sessions s
JOIN movies m ON m.id = s.movie_id
JOIN genres g ON g.id = m.genre_id
JOIN halls  h ON h.id = s.hall_id;

-- Выручка и продажи по каждому фильму
CREATE VIEW v_movie_revenue AS
SELECT
    m.id                       AS movie_id,
    m.title,
    g.name                     AS genre,
    COUNT(DISTINCT s.id)       AS sessions_count,
    COUNT(t.id)                AS tickets_sold,
    COALESCE(SUM(t.price), 0)  AS revenue
FROM movies m
JOIN genres g        ON g.id = m.genre_id
LEFT JOIN sessions s ON s.movie_id = m.id
LEFT JOIN tickets t  ON t.session_id = s.id AND t.status <> 'cancelled'
GROUP BY m.id, m.title, g.name;
