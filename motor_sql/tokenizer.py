"""Tokenizador SQL (etapa 1 del pipeline)."""
from dataclasses import dataclass
from typing import List

KEYWORDS = {
    "SELECT", "FROM", "WHERE", "GROUP", "BY", "ORDER", "LIMIT", "OFFSET",
    "JOIN", "INNER", "LEFT", "RIGHT", "OUTER", "FULL", "CROSS", "ON", "USING",
    "AND", "OR", "NOT", "AS", "ASC", "DESC", "EXPLAIN",
    "COUNT", "SUM", "AVG", "MIN", "MAX",
    "DISTINCT", "ALL",
}

@dataclass
class Token:
    kind: str   # KEYWORD, IDENT, NUMBER, STRING, OP, COMMA, DOT, STAR, LPAREN, RPAREN, SEMI, EOF
    value: str
    pos: int

    def __repr__(self):
        return f"Token({self.kind},{self.value!r})"


def tokenize(sql: str) -> List[Token]:
    toks: List[Token] = []
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if c.isspace():
            i += 1
            continue
        if c == '-' and i + 1 < n and sql[i + 1] == '-':  # comentario --
            while i < n and sql[i] != '\n':
                i += 1
            continue
        if c == "'":
            j = i + 1
            buf = []
            while j < n:
                if sql[j] == "'" and j + 1 < n and sql[j + 1] == "'":
                    buf.append("'")
                    j += 2
                elif sql[j] == "'":
                    break
                else:
                    buf.append(sql[j])
                    j += 1
            if j >= n:
                raise SyntaxError("string sin cerrar")
            toks.append(Token("STRING", "".join(buf), i))
            i = j + 1
            continue
        if c == '"':  # identificador entrecomillado
            j = sql.find('"', i + 1)
            if j < 0:
                raise SyntaxError('identificador " sin cerrar')
            toks.append(Token("IDENT", sql[i + 1:j], i))
            i = j + 1
            continue
        if c.isdigit() or (c == '.' and i + 1 < n and sql[i + 1].isdigit()):
            j = i
            dot = False
            while j < n and (sql[j].isdigit() or (sql[j] == '.' and not dot)):
                if sql[j] == '.':
                    dot = True
                j += 1
            toks.append(Token("NUMBER", sql[i:j], i))
            i = j
            continue
        if c.isalpha() or c == '_':
            j = i
            while j < n and (sql[j].isalnum() or sql[j] in ('_',)):
                j += 1
            word = sql[i:j]
            up = word.upper()
            toks.append(Token("KEYWORD" if up in KEYWORDS else "IDENT", word, i))
            i = j
            continue
        two = sql[i:i + 2]
        if two in ("<=", ">=", "!=", "<>", "||"):
            toks.append(Token("OP", two, i))
            i += 2
            continue
        if c in "=<>+-/%":
            toks.append(Token("OP", c, i))
            i += 1
            continue
        if c == "*":
            toks.append(Token("STAR", c, i))
            i += 1
            continue
        if c == ",":
            toks.append(Token("COMMA", c, i))
            i += 1
            continue
        if c == ".":
            toks.append(Token("DOT", c, i))
            i += 1
            continue
        if c == "(":
            toks.append(Token("LPAREN", c, i))
            i += 1
            continue
        if c == ")":
            toks.append(Token("RPAREN", c, i))
            i += 1
            continue
        if c == ";":
            toks.append(Token("SEMI", c, i))
            i += 1
            continue
        raise SyntaxError(f"caracter inesperado {c!r} en pos {i}")
    toks.append(Token("EOF", "", n))
    return toks
