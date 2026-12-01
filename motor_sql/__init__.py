"""Motor SQL sobre CSV/Parquet: tokenizer -> parser (AST) -> planificador -> operadores volcano."""
from .tokenizer import tokenize
from .parser import parse, parse_explain
from .planner import plan
from .engine import Engine

__all__ = ["tokenize", "parse", "parse_explain", "plan", "Engine"]
__version__ = "0.1.0"
