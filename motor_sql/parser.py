"""Parser SQL -> AST (etapa 2). Soporta el subconjunto pedido."""
from dataclasses import dataclass, field
from typing import List, Optional, Union
from .tokenizer import Token, tokenize

# ---------------- AST ----------------

@dataclass
class ColumnRef:
    table: Optional[str]  # alias o None
    column: str
    def __repr__(self):
        return f"{self.table}.{self.column}" if self.table else self.column

@dataclass
class Literal:
    value: object
    def __repr__(self):
        return repr(self.value)

@dataclass
class Star:
    pass

@dataclass
class TableStar:
    table: str

@dataclass
class FuncCall:
    name: str
    args: list
    distinct: bool = False

@dataclass
class BinaryOp:
    op: str
    left: object
    right: object

@dataclass
class UnaryOp:
    op: str
    expr: object

@dataclass
class AliasedExpr:
    expr: object
    alias: Optional[str] = None

@dataclass
class TableRef:
    name: str
    alias: Optional[str] = None

@dataclass
class JoinClause:
    right: TableRef
    left_key: object   # ColumnRef
    right_key: object  # ColumnRef
    join_type: str = "INNER"

@dataclass
class OrderKey:
    expr: object
    desc: bool = False

@dataclass
class SelectStmt:
    columns: list
    from_: TableRef
    joins: List[JoinClause] = field(default_factory=list)
    where: Optional[object] = None
    group_by: List[object] = field(default_factory=list)
    order_by: List[OrderKey] = field(default_factory=list)
    limit: Optional[int] = None
    offset: Optional[int] = None

Expr = Union[ColumnRef, Literal, Star, TableStar, FuncCall, BinaryOp, UnaryOp]

AGG_FUNCS = {"COUNT", "SUM", "AVG", "MIN", "MAX"}

# ---------------- Parser ----------------

class Parser:
    def __init__(self, toks: List[Token]):
        self.t = toks
        self.i = 0

    def peek(self) -> Token:
        return self.t[self.i]

    def next(self) -> Token:
        tok = self.t[self.i]
        self.i += 1
        return tok

    def expect(self, kind, value=None):
        tok = self.next()
        if tok.kind != kind or (value is not None and tok.value.upper() != value.upper()):
            raise SyntaxError(f"se esperaba {kind} {value}, llego {tok}")
        return tok

    def match_kw(self, *words) -> bool:
        if self.peek().kind == "KEYWORD" and self.peek().value.upper() in words:
            self.next()
            return True
        return False

    def match(self, kind, value=None) -> bool:
        p = self.peek()
        if p.kind == kind and (value is None or p.value == value):
            self.next()
            return True
        return False

    # entry
    def parse_select(self) -> SelectStmt:
        self.expect("KEYWORD", "SELECT")
        cols = self.parse_select_list()
        self.expect("KEYWORD", "FROM")
        frm = self.parse_table_ref()
        joins = []
        while self.peek().kind == "KEYWORD" and self.peek().value.upper() in ("JOIN", "INNER", "LEFT", "CROSS"):
            joins.append(self.parse_join())
            if len(joins) > 1:
                raise SyntaxError("solo se soporta JOIN de dos tablas (un JOIN)")
        where = None
        if self.match_kw("WHERE"):
            where = self.parse_or()
        group_by = []
        if self.match_kw("GROUP"):
            self.expect("KEYWORD", "BY")
            group_by = self.parse_expr_list()
        order_by = []
        if self.match_kw("ORDER"):
            self.expect("KEYWORD", "BY")
            order_by = self.parse_order_list()
        limit = None
        if self.match_kw("LIMIT"):
            tok = self.expect("NUMBER")
            limit = int(float(tok.value))
        offset = None
        if self.match_kw("OFFSET"):
            tok = self.expect("NUMBER")
            offset = int(float(tok.value))
        self.match("SEMI")
        return SelectStmt(cols, frm, joins, where, group_by, order_by, limit, offset)

    def parse_table_ref(self) -> TableRef:
        tok = self.next()
        if tok.kind not in ("IDENT", "KEYWORD"):
            raise SyntaxError(f"se esperaba tabla, llego {tok}")
        name = tok.value
        alias = None
        if self.match_kw("AS"):
            alias = self.expect("IDENT").value if self.peek().kind == "IDENT" else self.next().value
        elif self.peek().kind == "IDENT":
            alias = self.next().value
        return TableRef(name, alias or name)

    def parse_join(self) -> JoinClause:
        # [INNER | LEFT [OUTER] | CROSS] JOIN tabla ON col = col
        jtype = "INNER"
        if self.match_kw("INNER"):
            jtype = "INNER"
        elif self.match_kw("LEFT"):
            self.match_kw("OUTER")
            jtype = "LEFT"
            raise SyntaxError("solo INNER JOIN implementado (LEFT no soportado)")
        elif self.match_kw("CROSS"):
            jtype = "CROSS"
        self.expect("KEYWORD", "JOIN")
        right = self.parse_table_ref()
        self.expect("KEYWORD", "ON")
        left = self.parse_or()
        # ON debe ser igualdad entre columnas: t.a = t.b
        if not (isinstance(left, BinaryOp) and left.op in ("=", "==")):
            raise SyntaxError("ON solo soporta igualdad entre columnas (p.ej. a.id = b.a_id)")
        if not (isinstance(left.left, ColumnRef) and isinstance(left.right, ColumnRef)):
            raise SyntaxError("ON solo soporta col = col")
        return JoinClause(right, left.left, left.right, jtype)

    def parse_select_list(self):
        cols = []
        while True:
            if self.match("STAR"):
                cols.append(AliasedExpr(Star()))
            else:
                # table.* ?
                save = self.i
                tok = self.peek()
                if tok.kind in ("IDENT", "KEYWORD") and self.i + 2 < len(self.t) \
                        and self.t[self.i + 1].kind == "DOT" and self.t[self.i + 2].kind == "STAR":
                    tname = self.next().value
                    self.next(); self.next()
                    cols.append(AliasedExpr(TableStar(tname)))
                else:
                    e = self.parse_or()
                    alias = None
                    if self.match_kw("AS"):
                        at = self.next()
                        alias = at.value
                    elif self.peek().kind == "IDENT":
                        # alias implicito solo si no es keyword de clausula
                        alias = self.next().value
                    cols.append(AliasedExpr(e, alias))
            if not self.match("COMMA"):
                break
        return cols

    def parse_expr_list(self):
        es = [self.parse_or()]
        while self.match("COMMA"):
            es.append(self.parse_or())
        return es

    def parse_order_list(self):
        out = []
        while True:
            e = self.parse_or()
            desc = False
            if self.peek().kind == "KEYWORD" and self.peek().value.upper() in ("ASC", "DESC"):
                desc = self.next().value.upper() == "DESC"
            out.append(OrderKey(e, desc))
            if not self.match("COMMA"):
                break
        return out

    # precedencia: OR < AND < NOT < comparacion < aditiva < mult < unaria < primaria
    def parse_or(self):
        e = self.parse_and()
        while self.match_kw("OR"):
            e = BinaryOp("OR", e, self.parse_and())
        return e

    def parse_and(self):
        e = self.parse_not()
        while self.match_kw("AND"):
            e = BinaryOp("AND", e, self.parse_not())
        return e

    def parse_not(self):
        if self.match_kw("NOT"):
            return UnaryOp("NOT", self.parse_not())
        return self.parse_cmp()

    def parse_cmp(self):
        e = self.parse_add()
        p = self.peek()
        if p.kind == "OP" and p.value in ("=", "!=", "<>", "<", "<=", ">", ">="):
            op = self.next().value
            if op == "<>":
                op = "!="
            return BinaryOp(op, e, self.parse_add())
        return e

    def parse_add(self):
        e = self.parse_mul()
        while self.peek().kind == "OP" and self.peek().value in ("+", "-"):
            op = self.next().value
            e = BinaryOp(op, e, self.parse_mul())
        return e

    def parse_mul(self):
        e = self.parse_unary()
        while True:
            p = self.peek()
            if p.kind == "OP" and p.value in ("/", "%"):
                op = self.next().value
                e = BinaryOp(op, e, self.parse_unary())
            elif p.kind == "STAR":
                self.next()
                e = BinaryOp("*", e, self.parse_unary())
            else:
                break
        return e

    def parse_unary(self):
        if self.peek().kind == "OP" and self.peek().value in ("+", "-"):
            op = self.next().value
            return UnaryOp(op, self.parse_unary())
        return self.parse_primary()

    def parse_primary(self):
        p = self.peek()
        if p.kind == "NUMBER":
            self.next()
            v = float(p.value) if "." in p.value else int(p.value)
            return Literal(v)
        if p.kind == "STRING":
            self.next()
            return Literal(p.value)
        if p.kind == "KEYWORD" and p.value.upper() == "COUNT":
            return self.parse_funccall()
        if p.kind == "KEYWORD" and p.value.upper() in ("SUM", "AVG", "MIN", "MAX"):
            return self.parse_funccall()
        if p.kind == "LPAREN":
            self.next()
            e = self.parse_or()
            self.expect("RPAREN")
            return e
        if p.kind == "STAR":
            self.next()
            return Star()
        if p.kind in ("IDENT", "KEYWORD"):
            name = self.next().value
            if self.match("DOT"):
                col = self.next()
                if col.kind not in ("IDENT", "KEYWORD"):
                    raise SyntaxError(f"columna esperada tras '.', llego {col}")
                return ColumnRef(name, col.value)
            if self.match("LPAREN"):
                raise SyntaxError(f"funcion {name} no soportada (solo COUNT/SUM/AVG/MIN/MAX)")
            # NULL / TRUE / FALSE como literales
            up = name.upper()
            if up == "NULL":
                return Literal(None)
            return ColumnRef(None, name)
        raise SyntaxError(f"expresion inesperada: {p}")


    def parse_funccall(self):
        name = self.next().value.upper()
        self.expect("LPAREN")
        distinct = self.match_kw("DISTINCT")
        args = []
        if self.match("STAR"):
            args = [Star()]
        elif self.peek().kind != "RPAREN":
            args = [self.parse_or()]
            while self.match("COMMA"):
                args.append(self.parse_or())
        self.expect("RPAREN")
        return FuncCall(name, args, distinct)


def parse(sql: str) -> SelectStmt:
    toks = tokenize(sql)
    return Parser(toks).parse_select()


def parse_explain(sql: str):
    """Devuelve (is_explain, stmt). Acepta 'EXPLAIN SELECT ...'."""
    toks = tokenize(sql)
    if toks and toks[0].kind == "KEYWORD" and toks[0].value.upper() == "EXPLAIN":
        return True, Parser(toks[1:]).parse_select()
    return False, Parser(toks).parse_select()
