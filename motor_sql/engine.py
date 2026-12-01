"""Engine: registro de tablas, execute(), explain()."""
import time
from typing import Dict, Tuple, List
from . import parser as P
from .parser import parse, parse_explain
from .planner import plan, explain as fmt_plan
from .operators import build
from .io import CsvSource, ParquetSource


class Engine:
    def __init__(self):
        self.sources: Dict[str, object] = {}
        self.schemas: Dict[str, List[str]] = {}   # nombre registrado -> columnas
        self.last_stats: dict = {}
        self.last_plan = None

    # ---- registro ----
    def register_csv(self, name: str, path: str):
        src = CsvSource(path)
        self.sources[name] = src
        self.schemas[name] = src.columns
        return self

    def register_parquet(self, name: str, path: str):
        src = ParquetSource(path)
        self.sources[name] = src
        self.schemas[name] = src.columns
        return self

    def register_rows(self, name: str, columns: List[str], rows: List[tuple]):
        """Registra una tabla en memoria (util para tests)."""
        class Mem:
            def __init__(self, columns, rows):
                self.columns = columns
                self._rows = rows
            def iter_rows(self):
                for r in self._rows:
                    yield dict(zip(self.columns, r))
        self.sources[name] = Mem(columns, rows)
        self.schemas[name] = columns
        return self

    # ---- ejecucion ----
    def _schemas_by_alias(self, stmt) -> Dict[str, list]:
        out = {stmt.from_.alias: self.schemas[stmt.from_.name]}
        for j in stmt.joins:
            out[j.right.alias] = self.schemas[j.right.name]
        return out

    def execute(self, sql: str, enable_pushdown: bool = True) -> Tuple[List[str], List[dict], dict]:
        is_exp, stmt = parse_explain(sql)
        if is_exp:
            raise ValueError("usa engine.explain() para EXPLAIN")
        schemas = self._schemas_by_alias(stmt)
        root = plan(stmt, schemas, enable_pushdown=enable_pushdown)
        self.last_plan = root
        stats = {"pushdown": enable_pushdown}
        op = build(root, self.sources, stats)
        t0 = time.perf_counter()
        op.open()
        cols = None
        out: List[dict] = []
        while True:
            r = op.next()
            if r is None:
                break
            if cols is None:
                cols = list(r.keys())
            out.append(r)
        op.close()
        dt = time.perf_counter() - t0
        stats["elapsed_s"] = dt
        stats["rows_out"] = len(out)
        self.last_stats = stats
        return (cols or [], out, stats)

    def explain(self, sql: str, enable_pushdown: bool = True) -> str:
        sql2 = sql
        is_exp, stmt = parse_explain(sql)
        schemas = self._schemas_by_alias(stmt)
        root = plan(stmt, schemas, enable_pushdown=enable_pushdown)
        head = f"EXPLAIN (pushdown={'ON' if enable_pushdown else 'OFF'})"
        return head + "\n" + fmt_plan(root)
