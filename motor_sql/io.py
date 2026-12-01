"""Lectura de tablas CSV / Parquet con predicate pushdown en el scan."""
import csv
from typing import Iterator, Tuple, List, Dict, Any


def _coerce(v: str):
    if v == "" or v is None:
        return None
    v = v.strip()
    if v == "":
        return None
    try:
        return int(v)
    except ValueError:
        pass
    try:
        return float(v)
    except ValueError:
        pass
    return v


class CsvSource:
    def __init__(self, path: str):
        self.path = path
        with open(path, newline='', encoding='utf-8') as f:
            r = csv.reader(f)
            try:
                self.columns = next(r)
            except StopIteration:
                self.columns = []
            self.columns = [c.strip() for c in self.columns]

    def iter_rows(self) -> Iterator[Dict[str, Any]]:
        with open(self.path, newline='', encoding='utf-8') as f:
            r = csv.DictReader(f)
            for rec in r:
                yield {k.strip(): _coerce(v) for k, v in rec.items()}


class ParquetSource:
    def __init__(self, path: str):
        self.path = path
        try:
            import pyarrow.parquet as pq
        except ImportError as e:
            raise RuntimeError(
                "leer Parquet requiere 'pyarrow' (no instalado en este entorno). "
                "Instala con: pip install pyarrow pandas. "
                "Mientras tanto usa CSV, el plan y los operadores son identicos."
            ) from e
        t = pq.read_table(path)
        self.columns = t.column_names
        self._table = t

    def iter_rows(self) -> Iterator[Dict[str, Any]]:
        for batch in self._table.to_batches():
            d = batch.to_pydict()
            n = len(batch)
            for i in range(n):
                yield {k: d[k][i] for k in self.columns}
