import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from motor_sql.engine import Engine


def make_engine():
    e = Engine()
    e.register_rows("users", ["id", "name", "age", "city"], [
        (1, "ana", 25, "Madrid"),
        (2, "bob", 70, "Bilbao"),
        (3, "cid", 65, "Madrid"),
        (4, "dan", 40, "Bilbao"),
    ])
    e.register_rows("orders", ["id", "user_id", "amount", "status"], [
        (1, 1, 100.0, "paid"),
        (2, 2, 500.0, "paid"),
        (3, 2, 10.0, "pending"),
        (4, 3, 200.0, "paid"),
    ])
    return e


def test_where():
    e = make_engine()
    cols, rows, _ = e.execute("SELECT name, age FROM users WHERE age > 60 ORDER BY age DESC")
    assert [(r["name"], r["age"]) for r in rows] == [("bob", 70), ("cid", 65)], rows


def test_group_by():
    e = make_engine()
    cols, rows, _ = e.execute("SELECT city, COUNT(*) AS n, AVG(age) AS a FROM users GROUP BY city ORDER BY city")
    d = {r["city"]: (r["n"], r["a"]) for r in rows}
    assert d == {"Bilbao": (2, 55.0), "Madrid": (2, 45.0)}, rows


def test_join():
    e = make_engine()
    cols, rows, _ = e.execute(
        "SELECT u.name, o.amount FROM users u JOIN orders o ON u.id = o.user_id "
        "WHERE o.status = 'paid' ORDER BY o.amount DESC")
    assert [(r["name"], r["amount"]) for r in rows] == [("bob", 500.0), ("cid", 200.0), ("ana", 100.0)], rows


def test_join_group_limit():
    e = make_engine()
    cols, rows, _ = e.execute(
        "SELECT u.city, SUM(o.amount) AS total FROM users u JOIN orders o ON u.id = o.user_id "
        "WHERE o.status = 'paid' GROUP BY u.city ORDER BY total DESC LIMIT 1")
    assert rows == [{"city": "Bilbao", "total": 500.0}], rows


def test_pushdown_same_result():
    e = make_engine()
    sql = ("SELECT u.city, COUNT(*) AS n FROM users u JOIN orders o ON u.id = o.user_id "
           "WHERE o.status = 'paid' AND u.age > 30 GROUP BY u.city ORDER BY n DESC")
    c1, r1, _ = e.execute(sql, enable_pushdown=True)
    c2, r2, _ = e.execute(sql, enable_pushdown=False)
    assert r1 == r2 and c1 == c2


def test_explain_shows_pushdown():
    e = make_engine()
    on = e.explain("SELECT id FROM users WHERE age > 30", enable_pushdown=True)
    off = e.explain("SELECT id FROM users WHERE age > 30", enable_pushdown=False)
    assert "pushdown=[(age > 30)]" in on, on
    assert "pushdown=[—]" in off and "Filter" in off, off


def test_star_and_limit_offset():
    e = make_engine()
    cols, rows, _ = e.execute("SELECT * FROM users ORDER BY id LIMIT 2 OFFSET 1")
    assert [r["users.id"] for r in rows] == [2, 3], rows


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"OK {fn.__name__}")
    print(f"{len(fns)} tests passed")
