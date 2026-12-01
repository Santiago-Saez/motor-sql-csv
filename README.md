# Motor SQL sobre CSV/Parquet (Python, solo stdlib)

SELECT con `WHERE`, `GROUP BY`, `ORDER BY`, `LIMIT` y `JOIN` de dos tablas,
ejecutado sobre ficheros CSV (y Parquet si hay `pyarrow`) mediante el pipeline:

```
SQL → tokenizador → parser (AST) → planificador lógico → operadores volcano (open/next/close)
```

## Estructura

| Fichero | Etapa |
|---|---|
| `motor_sql/tokenizer.py` | SQL → tokens |
| `motor_sql/parser.py` | tokens → AST (`SelectStmt`, `ColumnRef`, `BinaryOp`, `FuncCall`, …) |
| `motor_sql/planner.py` | AST → plan lógico (`Scan/Filter/HashJoin/Aggregate/Project/Sort/Limit`) + `EXPLAIN` |
| `motor_sql/operators.py` | plan → operadores iterador volcano + `eval_expr` |
| `motor_sql/engine.py` | `Engine`: registro de tablas, `execute()`, `explain()` |
| `motor_sql/io.py` | `CsvSource` (stdlib) / `ParquetSource` (opcional, requiere `pyarrow`) |
| `bench/gen_data.py` | genera `data/users.csv` + `data/orders.csv` (determinista) |
| `bench/bench_vs_sqlite.py` | compara motor (pushdown ON/OFF) vs `sqlite3` |

## Uso

```bash
python3 bench/gen_data.py 20000 100000   # dataset de prueba
python3 -m motor_sql --table users=data/users.csv "SELECT city, COUNT(*) AS n FROM users WHERE age > 60 GROUP BY city ORDER BY n DESC"
python3 -m motor_sql --table users=data/users.csv --table orders=data/orders.csv \
  "EXPLAIN SELECT u.city, SUM(o.amount) AS t FROM users u JOIN orders o ON u.id = o.user_id WHERE o.status='paid' GROUP BY u.city"
python3 tests/test_engine.py              # 7 tests (stdlib)
python3 bench/bench_vs_sqlite.py          # benchmark honesto vs sqlite3
```

Parquet (opcional, sin dependencias instaladas aquí):
```python
eng.register_parquet("users", "data/users.parquet")  # requiere pip install pyarrow pandas
```
El plan y los operadores son idénticos; solo cambia la fuente de filas.

## Predicate pushdown

El planificador parte el `WHERE` en conjunciones y empuja a cada `Scan` las que
solo mencionan su tabla. El `EXPLAIN` lo muestra:

```
EXPLAIN (pushdown=ON)                        EXPLAIN (pushdown=OFF)
  HashJoin[ u.id = o.user_id ]                 Filter[((o.status='paid') AND (u.age>30))]
    Scan(u←users)  pushdown=[(u.age > 30)]        HashJoin[ u.id = o.user_id ]
    Scan(o←orders) pushdown=[(o.status='paid')]     Scan(u←users)  pushdown=[—]
                                                     Scan(o←orders) pushdown=[—]
```

Efecto medido (20k users × 100k orders, `Q3` join+agg): **1,3× más rápido** con
pushdown (0,94s vs 1,22s). En `Q4` (join+limit): **1,4×** (0,79s vs 1,09s).
El scan filtra fila a fila durante la lectura: con pushdown pasan
60k/100k filas de `orders` y 15,8k/20k de `users` al join, así que la tabla hash
se construye y sondea con menos tuplas. En `Q1` (filtro sin join) la mejora es
~1,0×: el filtro cuesta lo mismo en el scan que justo encima; el pushdown
importa cuando reduce la entrada de un operador caro (join, agregación, sort).
Límite honesto: el CSV se lee entero de todas formas; contra un formato
columnar con estadísticas (Parquet + row-groups) el ahorro incluiría I/O.

## JOIN por hash (y cuándo es mejor un merge join)

Implementado en `HashJoinOp`: materializa el lado derecho en un `dict`
clave→filas y sondea con el izquierdo. Coste medio `O(N+M)`, sin exigir orden.

Un **merge join** sería mejor cuando **ambas entradas ya vienen ordenadas por la
clave** (índice B-tree, sort previo, o ficheros Parquet ordenados): entonces une
en `O(N+M)` con `O(1)` de memoria y de forma *streaming*, mientras que el hash
join siempre materializa un lado entero en RAM (aquí, hasta 100k filas). También
gana el merge join si el `ORDER BY` pide la clave del join (se ahorra un sort) o
si la tabla hash no cabe en memoria y el hash join derramaría a disco. A cambio,
si las entradas no están ordenadas, el sort previo `O(N log N)` suele salir más
caro que el hash join: por eso el hash join es el valor por defecto.

## Comparativa honesta con sqlite3 (mismo dataset, mismas consultas)

`bench/bench_vs_sqlite.py`, 20k users × 100k orders, min de 3 reps:

| query | motor PD:ON | motor PD:OFF | sqlite3 | veredicto |
|---|---|---|---|---|
| Q1 filtro `age>60` | 0,170s | 0,181s | 0,004s | mismos resultados; sqlite **45×** |
| Q2 agg por ciudad | 0,176s | 0,179s | 0,006s | mismos; sqlite **29×** |
| Q3 join+agg filtrado | 0,938s | 1,216s | 0,045s | mismos; sqlite **21×** |
| Q4 join+limit | 0,794s | 1,086s | 0,018s | mismos; sqlite **44×** |

**sqlite3 gana por 20–45× en todo.** Es lo esperado y no es un empate técnico:
sqlite es C compilado con páginas B-tree, tipos nativos y décadas de optimización;
este motor es un intérprete Python fila a fila (cada `next()` evalúa el AST,
convierte tipos desde texto CSV y usa dicts por fila). El pushdown ayuda (1,3–1,4×
en joins) pero no cambia el orden de magnitud. Para acercarse habría que
vectorizar (columnas + NumPy/Arrow), compilar expresiones y leer Parquet por
columnas con estadísticas de row-groups — a propósito fuera del alcance pedido,
que era el pipeline clásico tokenizer→AST→plan→volcano. Nota: `Q4` necesitó
`ORDER BY amount DESC, name ASC` porque con empates el `LIMIT` no es
determinista en ningún motor.

## Alcance y límites conocidos

- Solo `INNER JOIN` de dos tablas con `ON col = col`; sin subconsultas, `NULL`
  con semántica simplificada (falso en `WHERE`), sin `LEFT/RIGHT JOIN`.
- Agregados: `COUNT/SUM/AVG/MIN/MAX`; `GROUP BY` + `ORDER BY` + `LIMIT/OFFSET`.
- Tipos inferidos por valor (`int`→`float`→texto); CSV leído con el módulo `csv`.
