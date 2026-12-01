"""CLI: python -m motor_sql.cli --table users=data/users.csv "SELECT ..." """
import argparse
import sys
from .engine import Engine


def main(argv=None):
    ap = argparse.ArgumentParser(description="Motor SQL sobre CSV/Parquet")
    ap.add_argument("sql", help="consulta SQL o EXPLAIN ...")
    ap.add_argument("--table", action="append", default=[], metavar="alias=path",
                    help="registra tabla (repetible). Extension .parquet usa Parquet.")
    ap.add_argument("--no-pushdown", action="store_true", help="desactiva predicate pushdown")
    ap.add_argument("--stats", action="store_true", help="muestra stats")
    args = ap.parse_args(argv)

    eng = Engine()
    for t in args.table:
        if "=" not in t:
            ap.error(f"--table debe ser alias=path, llego {t!r}")
        alias, path = t.split("=", 1)
        if path.endswith(".parquet"):
            eng.register_parquet(alias, path)
        else:
            eng.register_csv(alias, path)

    import re
    if re.match(r"^\s*EXPLAIN\b", args.sql, re.I):
        print(eng.explain(args.sql, enable_pushdown=not args.no_pushdown))
        return
    cols, rows, stats = eng.execute(args.sql, enable_pushdown=not args.no_pushdown)
    print(" | ".join(cols))
    print("-" * max(1, sum(len(c) + 3 for c in cols)))
    for r in rows[:100]:
        print(" | ".join(str(r.get(c)) for c in cols))
    if len(rows) > 100:
        print(f"... ({len(rows)} filas en total)")
    else:
        print(f"({len(rows)} filas)")
    if args.stats:
        print(stats)


if __name__ == "__main__":
    main()
