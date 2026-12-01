"""Planificador logico (etapa 3): AST -> arbol de plan con predicate pushdown."""
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Tuple
from . import parser as P


# ---- Nodos del plan logico ----
@dataclass
class Scan:
    table: str          # nombre registrado
    alias: str
    pushdown: list = field(default_factory=list)  # conjunciones empujadas
    def children(self): return []

@dataclass
class Filter:
    input: object
    predicate: object
    def children(self): return [self.input]

@dataclass
class HashJoin:
    left: object
    right: object
    left_key: object
    right_key: object
    def children(self): return [self.left, self.right]

@dataclass
class Aggregate:
    input: object
    group_keys: list
    aggs: list  # list[AggSpec]
    def children(self): return [self.input]

@dataclass
class AggSpec:
    func: str
    arg: object  # ColumnRef | Star | None
    alias: str

@dataclass
class Project:
    input: object
    projections: list  # list[AliasedExpr]
    def children(self): return [self.input]

@dataclass
class Sort:
    input: object
    keys: list
    def children(self): return [self.input]

@dataclass
class Limit:
    input: object
    limit: int
    offset: int = 0
    def children(self): return [self.input]


def split_conjunctions(pred) -> list:
    out = []
    def rec(e):
        if isinstance(e, P.BinaryOp) and e.op == "AND":
            rec(e.left); rec(e.right)
        else:
            out.append(e)
    rec(pred)
    return out


def combine(preds: list):
    if not preds:
        return None
    e = preds[0]
    for p in preds[1:]:
        e = P.BinaryOp("AND", e, p)
    return e


def refs_tables(expr, aliases: Dict[str, str]) -> set:
    """Tablas (alias) referenciadas por una expresion."""
    found = set()
    def rec(e):
        if isinstance(e, P.ColumnRef):
            if e.table:
                found.add(e.table)
            else:
                found.add("*unqualified*")
        elif isinstance(e, P.BinaryOp):
            rec(e.left); rec(e.right)
        elif isinstance(e, P.UnaryOp):
            rec(e.expr)
        elif isinstance(e, P.FuncCall):
            for a in e.args:
                rec(a)
    rec(expr)
    return found


def resolve_unqualified(expr, default_alias: str, all_aliases: dict):
    """Si una ColumnRef no tiene tabla, asignarle alias si solo hay una tabla con esa columna
    o el default. La resolucion definitiva de ambiguedad se hace en el Engine con el schema."""
    return expr  # se resuelve en tiempo de ejecucion/evaluacion


def plan(stmt: P.SelectStmt, schemas: Dict[str, list], enable_pushdown: bool = True):
    """Construye el plan logico. schemas: alias -> [columnas]."""
    aliases = {stmt.from_.alias: stmt.from_.name}
    for j in stmt.joins:
        aliases[j.right.alias] = j.right.name

    # 1) Scans
    left_scan = Scan(stmt.from_.name, stmt.from_.alias)
    node = left_scan
    join_infos = list(stmt.joins)
    right_scans = [Scan(j.right.name, j.right.alias) for j in join_infos]

    # 2) Pushdown: repartir conjunciones del WHERE por tabla
    leftover = []
    pushed = {stmt.from_.alias: []}
    for j in join_infos:
        pushed[j.right.alias] = []
    if stmt.where is not None:
        for conj in split_conjunctions(stmt.where):
            tbls = refs_tables(conj, aliases)
            if enable_pushdown and len(tbls) == 1:
                t = next(iter(tbls))
                if t == "*unqualified*":
                    # predicado sobre columna sin cualificar: solo empujable si hay 1 tabla
                    if len(aliases) == 1:
                        pushed[stmt.from_.alias].append(conj)
                    else:
                        leftover.append(conj)
                elif t in pushed:
                    pushed[t].append(conj)
                else:
                    leftover.append(conj)
            else:
                leftover.append(conj)

    left_scan.pushdown = pushed[stmt.from_.alias]
    for sc, j in zip(right_scans, join_infos):
        sc.pushdown = pushed[j.right.alias]

    # 3) Ensamblar joins (solo 1 permitido)
    if join_infos:
        j = join_infos[0]
        node = HashJoin(left_scan, right_scans[0], j.left_key, j.right_key)

    # 4) Filter residual (lo no empujado)
    residual = combine(leftover)
    if residual is not None:
        node = Filter(node, residual)

    # 5) Aggregate (si hay GROUP BY o funciones de agregacion en SELECT)
    has_agg = any(isinstance(a.expr, P.FuncCall) and a.expr.name in P.AGG_FUNCS for a in stmt.columns)
    if stmt.group_by or has_agg:
        aggs = []
        for a in stmt.columns:
            if isinstance(a.expr, P.FuncCall) and a.expr.name in P.AGG_FUNCS:
                fn = a.expr.name
                arg = a.expr.args[0] if a.expr.args else None
                alias = a.alias or (f"{fn.lower()}({getattr(arg,'column','*')})")
                aggs.append(AggSpec(fn, arg, alias))
        node = Aggregate(node, stmt.group_by, aggs)

    # 6) Project
    node = Project(node, stmt.columns)

    # 7) Sort
    if stmt.order_by:
        node = Sort(node, stmt.order_by)

    # 8) Limit
    if stmt.limit is not None or stmt.offset is not None:
        node = Limit(node, stmt.limit if stmt.limit is not None else 10**18,
                      stmt.offset or 0)
    return node


# ---- EXPLAIN ----
def fmt_expr(e) -> str:
    if isinstance(e, P.ColumnRef):
        return f"{e.table}.{e.column}" if e.table else e.column
    if isinstance(e, P.Literal):
        return repr(e.value)
    if isinstance(e, P.BinaryOp):
        return f"({fmt_expr(e.left)} {e.op} {fmt_expr(e.right)})"
    if isinstance(e, P.UnaryOp):
        return f"({e.op} {fmt_expr(e.expr)})"
    if isinstance(e, P.FuncCall):
        return f"{e.name}({', '.join(fmt_expr(a) if not isinstance(a, P.Star) else '*' for a in e.args)})"
    if isinstance(e, P.Star):
        return "*"
    if isinstance(e, P.TableStar):
        return f"{e.table}.*"
    return str(e)


def explain(node, indent=0) -> str:
    pad = "  " * indent
    if isinstance(node, Scan):
        pd = ", ".join(fmt_expr(p) for p in node.pushdown) or "—"
        return f"{pad}Scan({node.alias}←{node.table})  pushdown=[{pd}]"
    if isinstance(node, Filter):
        return f"{pad}Filter[{fmt_expr(node.predicate)}]\n" + explain(node.input, indent + 1)
    if isinstance(node, HashJoin):
        return (f"{pad}HashJoin[ {fmt_expr(node.left_key)} = {fmt_expr(node.right_key)} ]\n"
                + explain(node.left, indent + 1) + "\n" + explain(node.right, indent + 1))
    if isinstance(node, Aggregate):
        g = ", ".join(fmt_expr(k) for k in node.group_keys) or "—"
        a = ", ".join(f"{s.func}({fmt_expr(s.arg) if not isinstance(s.arg, P.Star) else '*'}) AS {s.alias}" for s in node.aggs) or "—"
        return f"{pad}Aggregate GROUP BY [{g}] aggs=[{a}]\n" + explain(node.input, indent + 1)
    if isinstance(node, Project):
        cols = []
        for a in node.projections:
            e = a.expr
            s = fmt_expr(e) if not isinstance(e, (P.Star, P.TableStar)) else (fmt_expr(e))
            cols.append(f"{s} AS {a.alias}" if a.alias else s)
        return f"{pad}Project[{', '.join(cols)}]\n" + explain(node.input, indent + 1)
    if isinstance(node, Sort):
        k = ", ".join(f"{fmt_expr(o.expr)}{' DESC' if o.desc else ''}" for o in node.keys)
        return f"{pad}Sort[{k}]\n" + explain(node.input, indent + 1)
    if isinstance(node, Limit):
        return f"{pad}Limit[{node.limit} OFFSET {node.offset}]\n" + explain(node.input, indent + 1)
    return pad + repr(node)
