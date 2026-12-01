#!/usr/bin/env python3
"""Benchmark honesto: motor propio (con/sin pushdown) vs sqlite3, mismo dataset y consultas.

Ejecucion: python3 bench/bench_vs_sqlite.py [n_users] [n_orders]
Requiere solo stdlib. Genera data/*.csv si no existen, los carga en sqlite,
corre Q1..Q4 y reporta tiempos medios + verificacion de igualdad de resultados.
"""
import csv
import sqlite3
import sys
import time
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from motor_sql.engine import Engine

QUERIES = {
    "Q1_filtro_simple": "SELECT id, name, age FROM users WHERE age > 60",
    "Q2_agregacion": "SELECT city, COUNT(*) AS n, AVG(age) AS avg_age FROM users GROUP BY city ORDER BY n DESC",
    "Q3_join_filtrado": ("SELECT u.city, COUNT(*) AS n, SUM(o.amount) AS total FROM users u "
                          "JOIN orders o ON u.id = o.user_id "
                          "WHERE o.status = 'paid' AND u.age > 30 "
                          "GROUP BY u.city ORDER BY total DESC"),
    "Q4_join_limit": ("SELECT u.name, o.amount FROM users u JOIN orders o ON u.id = o.user_id "
                      "WHERE o.amount > 400 ORDER BY o.amount DESC, u.name ASC LIMIT 10"),
}

SQLITE_MAP = {
    # sqlite necesita nombres reales de tabla; nuestro alias u/o vale igual
    "Q1_filtro_simple": "SELECT id, name, age FROM users WHERE age > 60",
    "Q2_agregacion": "SELECT city, COUNT(*) AS n, AVG(age) AS avg_age FROM users GROUP BY city ORDER BY n DESC",
    "Q3_join_filtrado": ("SELECT u.city, COUNT(*) AS n, SUM(o.amount) AS total FROM users u "
                          "JOIN orders o ON u.id = o.user_id "
                          "WHERE o.status = 'paid' AND u.age > 30 "
                          "GROUP BY u.city ORDER BY total DESC"),
    "Q4_join_limit": ("SELECT u.name, o.amount FROM users u JOIN orders o ON u.id = o.user_id "
                      "WHERE o.amount > 400 ORDER BY o.amount DESC, u.name ASC LIMIT 10"),
}


def load_sqlite(db_path, datadir="data"):
    if os.path.exists(db_path):
        os.remove(db_path)
    con = sqlite3.connect(db_path)
    cur = con.cursor()
    cur.execute("CREATE TABLE users(id INTEGER, name TEXT, age INTEGER, city TEXT)")
    cur.execute("CREATE TABLE orders(id INTEGER, user_id INTEGER, amount REAL, status TEXT)")
    for tbl in ("users", "orders"):
        with open(f"{datadir}/{tbl}.csv", newline="") as f:
            r = csv.DictReader(f)
            rows = [(int(x["id"]) if tbl == "users" or k == "id" or k == "user_id" else x)
                     for x in []]
            data = []
            for rec in r:
                if tbl == "users":
                    data.append((int(rec["id"]), rec["name"], int(rec["age"]), rec["city"]))
                else:
                    data.append((int(rec["id"]), int(rec["user_id"]), float(rec["amount"]), rec["status"]))
            cur.executemany(f"INSERT INTO {tbl} VALUES ({','.join('?' * len(data[0]))})", data)
    con.commit()
    return con


def timeit(fn, reps=3):
    ts = []
    out = None
    for _ in range(reps):
        t0 = time.perf_counter()
        out = fn()
        ts.append(time.perf_counter() - t0)
    return min(ts), sum(ts) / len(ts), out


def norm(rows, cols):
    # normaliza a tuplas redondeadas para comparar motor vs sqlite
    out = []
    for r in rows:
        if isinstance(r, dict):
            out.append(tuple(round(r[c], 6) if isinstance(r.get(c), float) else r.get(c) for c in cols))
        else:
            out.append(tuple(round(v, 6) if isinstance(v, float) else v for v in r))
    return sorted(out, key=str)


def main():
    n_users = int(sys.argv[1]) if len(sys.argv) > 1 else 20_000
    n_orders = int(sys.argv[2]) if len(sys.argv) > 2 else 100_000
    datadir = "data"
    if not (os.path.exists(f"{datadir}/users.csv") and os.path.exists(f"{datadir}/orders.csv")):
        sys.path.insert(0, "bench")
        from gen_data import gen
        gen(datadir, n_users, n_orders)
    else:
        print(f"usando {datadir}/*.csv existentes")

    eng = Engine().register_csv("users", f"{datadir}/users.csv").register_csv("orders", f"{datadir}/orders.csv")

    con = load_sqlite("/tmp/opencode/bench.db", datadir)
    cur = con.cursor()

    print(f"\n=== dataset: users + orders ({datadir}) ===")
    print(eng.explain(QUERIES["Q3_join_filtrado"], enable_pushdown=True))
    print()
    print(eng.explain(QUERIES["Q3_join_filtrado"], enable_pushdown=False))

    print("\n=== resultados (min/media de 3 reps) ===")
    print(f"{'query':<18} {'motor PD:ON':>14} {'motor PD:OFF':>14} {'sqlite3':>12}  veredicto")
    for qid, sql in QUERIES.items():
        s_onsql = sql
        _, rows_on, st_on = eng.execute(s_onsql, enable_pushdown=True)
        _, rows_off, st_off = eng.execute(s_onsql, enable_pushdown=False)
        t_on_min, t_on_avg, _ = timeit(lambda: eng.execute(s_onsql, enable_pushdown=True)[1])
        t_off_min, t_off_avg, _ = timeit(lambda: eng.execute(s_onsql, enable_pushdown=False)[1])
        lite_sql = SQLITE_MAP[qid]
        def run_lite():
            cur.execute(lite_sql)
            cols = [d[0] for d in cur.description]
            return cols, cur.fetchall()
        (t_lite_min, t_lite_avg, (lcols, lrows)) = timeit(run_lite)
        cols_on, _, _ = eng.execute(s_onsql, enable_pushdown=True)
        ok = "OK" if norm(rows_on, cols_on) == norm(lrows, lcols) else "DIFIERE!"
        push_gain = t_off_min / t_on_min if t_on_min > 0 else float("nan")
        print(f"{qid:<18} {t_on_min:>9.3f}s/{t_on_avg:.3f} {t_off_min:>9.3f}s/{t_off_avg:.3f} "
              f"{t_lite_min:>8.3f}s  {ok} (pushdown x{push_gain:.1f}, sqlite x{t_on_min / t_lite_min:.1f} mas rapido)")
        print(f"   leidas PD:ON={st_on.get('rows_read')} pasan={st_on.get('rows_passed')}  "
              f"PD:OFF pasan={st_off.get('rows_passed')}  out={len(rows_on)}")


if __name__ == "__main__":
    main()
