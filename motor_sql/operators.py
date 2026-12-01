"""Operadores volcano (iterador): open() / next() / close().

Fila = dict con claves cualificadas "alias.col" mas alias pelado "col"
para resolucion no ambigua.
"""
from . import parser as P
from .planner import Scan, Filter, HashJoin, Aggregate, Project, Sort, Limit, fmt_expr


def lookup(row: dict, ref: P.ColumnRef):
    if ref.table:
        k = f"{ref.table}.{ref.column}"
        if k in row:
            return row[k]
        # filas ya proyectadas: la salida usa el nombre pelado ("amount")
        if ref.column in row:
            return row[ref.column]
        raise KeyError(f"columna desconocida {k}")
    # sin cualificar: mirar solo claves cualificadas "alias.col"
    quals = [(k, v) for k, v in row.items() if "." in k and k.split(".")[-1] == ref.column]
    if len(quals) == 1:
        return quals[0][1]
    if len(quals) > 1:
        raise KeyError(f"columna ambigua '{ref.column}' (cualifica con alias)")
    # filas ya proyectadas/agregadas usan nombres pelados (n, total, ...)
    if ref.column in row:
        return row[ref.column]
    raise KeyError(f"columna desconocida '{ref.column}'")


def eval_expr(expr, row: dict):
    if isinstance(expr, P.Literal):
        return expr.value
    if isinstance(expr, P.ColumnRef):
        return lookup(row, expr)
    if isinstance(expr, P.BinaryOp):
        # AND/OR con semantica SQL (NULL -> False simplificado)
        if expr.op == "AND":
            return truthy(eval_expr(expr.left, row)) and truthy(eval_expr(expr.right, row))
        if expr.op == "OR":
            return truthy(eval_expr(expr.left, row)) or truthy(eval_expr(expr.right, row))
        l = eval_expr(expr.left, row)
        r = eval_expr(expr.right, row)
        return apply_cmp(expr.op, l, r)
    if isinstance(expr, P.UnaryOp):
        v = eval_expr(expr.expr, row)
        if expr.op == "NOT":
            return not truthy(v)
        if expr.op == "-":
            return None if v is None else -v
        if expr.op == "+":
            return v
        raise ValueError(f"op unario {expr.op}")
    if isinstance(expr, P.FuncCall):
        raise ValueError("FuncCall solo valida en Aggregate/Project (no evaluable por fila)")
    raise ValueError(f"expr no evaluable: {expr!r}")


def truthy(v) -> bool:
    return v is not None and v is not False and v != 0 and v != ""


def apply_cmp(op, l, r):
    if l is None or r is None:
        return False  # WHERE filtra NULL (semantica simplificada)
    # comparar numeros y strings tal cual
    if op in ("=", "=="):
        return l == r
    if op == "!=":
        return l != r
    try:
        if op == "<":
            return l < r
        if op == "<=":
            return l <= r
        if op == ">":
            return l > r
        if op == ">=":
            return l >= r
    except TypeError:
        # tipos mixtos (p.ej. str vs int): intentar comparar como string
        return str(l) < str(r) if op == "<" else str(l) != str(r)
    if op == "+":
        return l + r
    if op == "-":
        return l - r
    if op == "*":
        return l * r
    if op == "/":
        return l / r if r != 0 else None
    if op == "%":
        return l % r if r != 0 else None
    raise ValueError(f"op {op}")


class Op:
    def open(self): ...
    def next(self): ...
    def close(self): ...


class ScanOp(Op):
    """Lee el fichero y aplica el pushdown fila a fila (sin materializar de mas)."""
    def __init__(self, source, alias: str, pushdown: list, stats: dict):
        self.source = source
        self.alias = alias
        self.pushdown = pushdown
        self.stats = stats

    def open(self):
        self._it = self.source.iter_rows()
        self.stats.setdefault("rows_read", {}).setdefault(self.alias, 0)
        self.stats.setdefault("rows_passed", {}).setdefault(self.alias, 0)

    def next(self):
        for rec in self._it:
            self.stats["rows_read"][self.alias] += 1
            row = {f"{self.alias}.{k}": v for k, v in rec.items()}
            ok = True
            for p in self.pushdown:
                if not truthy(eval_expr(p, row)):
                    ok = False
                    break
            if ok:
                self.stats["rows_passed"][self.alias] += 1
                return row
        return None

    def close(self):
        pass


class FilterOp(Op):
    def __init__(self, child: Op, predicate):
        self.child = child
        self.predicate = predicate

    def open(self):
        self.child.open()

    def next(self):
        while True:
            r = self.child.next()
            if r is None:
                return None
            if truthy(eval_expr(self.predicate, r)):
                return r

    def close(self):
        self.child.close()


class HashJoinOp(Op):
    """JOIN por hash: construye tabla hash con el lado derecho, sondea con el izquierdo."""
    def __init__(self, left: Op, right: Op, left_key, right_key):
        self.left = left
        self.right = right
        self.left_key = left_key
        self.right_key = right_key

    def open(self):
        self.right.open()
        self.ht = {}
        n = 0
        while True:
            r = self.right.next()
            if r is None:
                break
            k = eval_expr(self.right_key, r)
            self.ht.setdefault(k, []).append(r)
            n += 1
        self.right.close()
        self.build_size = n
        self.left.open()
        self._probe = None
        self._queue = []

    def next(self):
        while True:
            if self._queue:
                return self._queue.pop(0)
            l = self.left.next()
            if l is None:
                return None
            k = eval_expr(self.left_key, l)
            for r in self.ht.get(k, []):
                merged = dict(l)
                for kk, vv in r.items():
                    if kk not in merged:
                        merged[kk] = vv
                    # claves cualificadas nunca colisionan (distinto alias);
                    # las peladas se quedan con el valor del left si hay colision
                self._queue.append(merged)
            # loop para servir la cola o pedir siguiente probe

    def close(self):
        self.left.close()


class AggregateOp(Op):
    def __init__(self, child: Op, group_keys: list, aggs: list):
        self.child = child
        self.group_keys = group_keys
        self.aggs = aggs

    def open(self):
        self.child.open()
        groups = {}
        order = []
        while True:
            r = self.child.next()
            if r is None:
                break
            gvals = tuple(eval_expr(k, r) for k in self.group_keys)
            if gvals not in groups:
                groups[gvals] = {"rows": [], "first": r}
                order.append(gvals)
            groups[gvals]["rows"].append(r)
        self._out = []
        for gvals in order:
            g = groups[gvals]
            out = {}
            for kexpr, kval in zip(self.group_keys, gvals):
                name = fmt_expr(kexpr)
                out[name] = kval
                if isinstance(kexpr, P.ColumnRef):
                    out[f"{kexpr.table}.{kexpr.column}" if kexpr.table else kexpr.column] = kval
                    out.setdefault(kexpr.column, kval)
            for spec in self.aggs:
                out[spec.alias] = self._compute(spec, g["rows"])
            self._out.append(out)
        self._i = 0
        self.child.close()

    def _compute(self, spec, rows):
        fn = spec.func
        arg = spec.arg
        if fn == "COUNT" and isinstance(arg, P.Star):
            return len(rows)
        vals = [eval_expr(arg, r) for r in rows]
        vals_nn = [v for v in vals if v is not None]
        if fn == "COUNT":
            return len(vals_nn)
        if not vals_nn:
            return None
        if fn == "SUM":
            return sum(vals_nn)
        if fn == "AVG":
            return sum(vals_nn) / len(vals_nn)
        if fn == "MIN":
            return min(vals_nn)
        if fn == "MAX":
            return max(vals_nn)
        raise ValueError(fn)

    def next(self):
        if self._i >= len(self._out):
            return None
        r = self._out[self._i]
        self._i += 1
        return r

    def close(self):
        pass


class ProjectOp(Op):
    def __init__(self, child: Op, projections: list):
        self.child = child
        self.projections = projections
        self.output_names = []
        for a in projections:
            e = a.expr
            if isinstance(e, P.Star):
                self.output_names.append("*expand*")
            elif isinstance(e, P.TableStar):
                self.output_names.append(f"{e.table}.*expand*")
            elif a.alias:
                self.output_names.append(a.alias)
            elif isinstance(e, P.ColumnRef):
                self.output_names.append(e.column)
            elif isinstance(e, P.FuncCall):
                self.output_names.append(f"{e.name.lower()}({getattr(e.args[0], 'column', '*')})" if e.args else e.name.lower())
            else:
                self.output_names.append(fmt_expr(e))

    def open(self):
        self.child.open()
        self._expanded = None

    def _expand_star(self, row):
        if self._expanded is None:
            names = sorted(row.keys())
            # para SELECT * mostrar solo una vez cada columna (las cualificadas)
            quals = sorted(k for k in row if "." in k)
            self._expanded = quals if quals else names
        return self._expanded

    def next(self):
        r = self.child.next()
        if r is None:
            return None
        # SELECT * o t.*: expandir
        if len(self.projections) == 1 and isinstance(self.projections[0].expr, (P.Star, P.TableStar)):
            e = self.projections[0].expr
            if isinstance(e, P.Star):
                cols = self._expand_star(r)
                return {c: r[c] for c in cols}
            else:
                cols = sorted(k for k in r if k.startswith(f"{e.table}."))
                return {c: r[c] for c in cols}
        out = {}
        for a, name in zip(self.projections, self.output_names):
            e = a.expr
            if isinstance(e, P.Star):
                for c in self._expand_star(r):
                    out[c] = r[c]
            elif isinstance(e, P.TableStar):
                for c in sorted(k for k in r if k.startswith(f"{e.table}.")):
                    out[c] = r[c]
            elif isinstance(e, P.FuncCall) and e.name in P.AGG_FUNCS:
                key = a.alias or name
                if key in r:
                    out[key] = r[key]
                else:
                    raise KeyError(f"agregacion {key} no encontrada (GROUP BY?)")
            elif isinstance(e, P.ColumnRef):
                out[name] = lookup(r, e)
            else:
                out[name] = eval_expr(e, r)
        return out

    def close(self):
        self.child.close()


class SortOp(Op):
    def __init__(self, child: Op, keys):
        self.child = child
        self.keys = keys

    def open(self):
        self.child.open()
        buf = []
        while True:
            r = self.child.next()
            if r is None:
                break
            buf.append(r)
        # orden estable multi-clave con DESC por clave: aplicar de atras adelante
        for k in reversed(self.keys):
            def one(r, k=k):
                try:
                    v = eval_expr(k.expr, r)
                except KeyError:
                    v = r.get(fmt_expr(k.expr))
                return (v is None, v)
            buf.sort(key=lambda r, k=k: one(r), reverse=k.desc)
        self._buf = buf
        self._i = 0
        self.child.close()

    def next(self):
        if self._i >= len(self._buf):
            return None
        r = self._buf[self._i]
        self._i += 1
        return r

    def close(self):
        pass


class LimitOp(Op):
    def __init__(self, child: Op, limit: int, offset: int = 0):
        self.child = child
        self.limit = limit
        self.offset = offset

    def open(self):
        self.child.open()
        self._n = 0
        self._skipped = 0

    def next(self):
        while self._skipped < self.offset:
            if self.child.next() is None:
                return None
            self._skipped += 1
        if self._n >= self.limit:
            return None
        r = self.child.next()
        if r is None:
            return None
        self._n += 1
        return r

    def close(self):
        self.child.close()


def build(node, sources: dict, stats: dict) -> Op:
    """Compila el plan logico a operadores volcano."""
    from .planner import Scan as LScan, Filter as LFilter, HashJoin as LJoin
    from .planner import Aggregate as LAgg, Project as LProj, Sort as LSort, Limit as LLim
    if isinstance(node, LScan):
        if node.table not in sources:
            raise KeyError(f"tabla '{node.table}' no registrada")
        return ScanOp(sources[node.table], node.alias, node.pushdown, stats)
    if isinstance(node, LFilter):
        return FilterOp(build(node.input, sources, stats), node.predicate)
    if isinstance(node, LJoin):
        return HashJoinOp(build(node.left, sources, stats), build(node.right, sources, stats),
                           node.left_key, node.right_key)
    if isinstance(node, LAgg):
        return AggregateOp(build(node.input, sources, stats), node.group_keys, node.aggs)
    if isinstance(node, LProj):
        return ProjectOp(build(node.input, sources, stats), node.projections)
    if isinstance(node, LSort):
        return SortOp(build(node.input, sources, stats), node.keys)
    if isinstance(node, LLim):
        return LimitOp(build(node.input, sources, stats), node.limit, node.offset)
    raise ValueError(f"nodo desconocido {node!r}")
