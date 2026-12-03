-- =====================================================================
--  Тестовые данные для кинотеатра «Синема»
--  Даты сеансов считаются от текущего дня, поэтому афиша всегда актуальна.
-- =====================================================================

INSERT INTO genres (name) VALUES
    ('Фантастика'), ('Комедия'), ('Драма'), ('Мультфильм'), ('Ужасы'), ('Боевик');

INSERT INTO movies (title, genre_id, duration_min, age_rating, release_year, description) VALUES
    ('Интерстеллар',                    1, 169, '12+', 2014, 'Команда исследователей отправляется через червоточину в поисках нового дома для человечества.'),
    ('Иван Васильевич меняет профессию', 2,  88, '6+',  1973, 'Машина времени переносит управдома Буншу и вора Милославского во времена Ивана Грозного.'),
    ('Брат',                            3, 100, '18+', 1997, 'Демобилизованный Данила Багров приезжает в Петербург к старшему брату.'),
    ('Начало',                          1, 148, '12+', 2010, 'Профессиональный вор крадёт секреты из подсознания людей во время сна.'),
    ('Головоломка',                     4,  95, '6+',  2015, 'Эмоции девочки Райли пытаются помочь ей освоиться в новом городе.'),
    ('Сияние',                          5, 146, '18+', 1980, 'Писатель с семьёй остаётся на зиму смотрителем пустого горного отеля.'),
    ('Джентльмены удачи',               2,  84, '0+',  1971, 'Заведующий детским садом выдаёт себя за опасного преступника.'),
    ('Матрица',                         6, 136, '16+', 1999, 'Хакер Нео узнаёт, что привычный мир — компьютерная симуляция.');

INSERT INTO halls (name, rows_count, seats_per_row) VALUES
    ('Зал 1 «Большой»', 8, 12),
    ('Зал 2 «Малый»',   5,  8),
    ('Зал 3 «VIP»',     3,  6);

-- Места генерируются рекурсивным CTE: для каждого зала все ряды × все места.
-- В VIP-зале все места VIP, в Большом зале VIP — последние два ряда.
WITH RECURSIVE n(i) AS (
    SELECT 1
    UNION ALL
    SELECT i + 1 FROM n WHERE i < 20
)
INSERT INTO seats (hall_id, row_num, seat_num, seat_type)
SELECT h.id, r.i, s.i,
       CASE
           WHEN h.name LIKE '%VIP%'                         THEN 'vip'
           WHEN h.rows_count >= 8 AND r.i > h.rows_count - 2 THEN 'vip'
           ELSE 'standard'
       END
FROM halls h
JOIN n r ON r.i <= h.rows_count
JOIN n s ON s.i <= h.seats_per_row;

-- Сеансы на 9 дней, начиная с сегодняшнего (запуск 3 декабря → афиша 3–11 декабря).
-- Дни × слоты расписания; фильм выбирается по формуле.
-- Сегодняшние сеансы, время которых уже прошло, не создаются (их запретил бы триггер).
WITH RECURSIVE days(d) AS (
    SELECT 0
    UNION ALL
    SELECT d + 1 FROM days WHERE d < 8
),
slots(hall_id, slot, tm, price) AS (
    VALUES (1, 0, '10:00', 350), (1, 1, '13:30', 400), (1, 2, '17:00', 450), (1, 3, '20:30', 500),
           (2, 0, '10:30', 300), (2, 1, '14:00', 300), (2, 2, '17:30', 350), (2, 3, '21:00', 400),
           (3, 0, '12:00', 900), (3, 1, '16:00', 900), (3, 2, '20:00', 1100)
)
INSERT INTO sessions (movie_id, hall_id, start_time, base_price)
SELECT ((d * 3 + slot * 5 + hall_id) % 8) + 1,
       hall_id,
       datetime(date('now', 'localtime', '+' || d || ' day') || ' ' || tm),
       price
FROM days, slots
WHERE datetime(date('now', 'localtime', '+' || d || ' day') || ' ' || tm) > datetime('now', 'localtime')
ORDER BY d, hall_id, slot;

INSERT INTO clients (full_name, phone, email) VALUES
    ('Иванов Иван',       '+79001112233', 'ivanov@mail.ru'),
    ('Петрова Анна',      '+79002223344', 'anna.p@yandex.ru'),
    ('Сидоров Пётр',      '+79003334455', NULL),
    ('Кузнецова Мария',   '+79004445566', 'maria.k@gmail.com'),
    ('Смирнов Алексей',   '+79005556677', 'smirnov@mail.ru'),
    ('Волкова Екатерина', '+79006667788', NULL);

-- Билеты: «псевдослучайно» продаём часть мест на каждом сеансе
INSERT INTO tickets (session_id, seat_id, client_id, price, status)
SELECT s.id,
       se.id,
       (se.id % 6) + 1,
       ROUND(s.base_price * CASE WHEN se.seat_type = 'vip' THEN 1.5 ELSE 1 END),
       CASE WHEN (se.id + s.id) % 4 = 0 THEN 'booked' ELSE 'paid' END
FROM sessions s
JOIN seats se ON se.hall_id = s.hall_id
WHERE (se.id + s.id * s.id) % (3 + s.id % 6) = 0;

-- Часть билетов отменяем — триггер запишет это в журнал
UPDATE tickets SET status = 'cancelled' WHERE id % 25 = 0;
