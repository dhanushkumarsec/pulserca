"""Strict read-only SQL validator using sqlglot."""

from __future__ import annotations

import sqlglot
from sqlglot import exp
from sqlglot.tokens import Tokenizer


class SQLValidationError(ValueError):
    """Raised when a SQL query violates read-only policy."""


FORBIDDEN_NODE_TYPES = tuple(
    t
    for t in (
        getattr(exp, "Insert", None),
        getattr(exp, "Update", None),
        getattr(exp, "Delete", None),
        getattr(exp, "Drop", None),
        getattr(exp, "Create", None),
        getattr(exp, "Alter", None),
        getattr(exp, "Command", None),
        getattr(exp, "Pragma", None),
        getattr(exp, "Attach", None),
        getattr(exp, "Detach", None),
        getattr(exp, "Merge", None),
        getattr(exp, "Transaction", None),
        getattr(exp, "Commit", None),
        getattr(exp, "Rollback", None),
    )
    if t is not None
)

FORBIDDEN_KEYWORDS = (
    "PRAGMA",
    "ATTACH",
    "DETACH",
    "INSERT",
    "UPDATE",
    "DELETE",
    "DROP",
    "CREATE",
    "ALTER",
    "REPLACE",
    "VACUUM",
    "REINDEX",
    "SAVEPOINT",
    "RELEASE",
    "BEGIN",
    "COMMIT",
    "ROLLBACK",
)

FORBIDDEN_FUNCTIONS = {"load_extension", "fts3_tokenizer", "writefile", "edit"}


def validate_and_limit_sql(sql: str, max_limit: int = 500, default_limit: int = 200) -> str:
    """Validate that `sql` is a single SELECT statement without comments or mutations."""
    if not sql or not sql.strip():
        raise SQLValidationError("Empty SQL query is not allowed.")

    stripped = sql.strip()
    if stripped.endswith(";"):
        stripped = stripped[:-1].strip()
    if not stripped:
        raise SQLValidationError("Empty SQL query is not allowed.")

    # Reject raw SQL comment tokens before parsing (blocks comment smuggling tricks)
    tokens = Tokenizer().tokenize(stripped)
    for tok in tokens:
        if tok.comments:
            raise SQLValidationError("SQL comments are not allowed in read-only queries.")
    if "--" in stripped or "/*" in stripped or "*/" in stripped:
        # Double-check via token stream: if any token isn't a string literal and contains comment markers
        non_string_sql = " ".join(t.text for t in tokens if t.token_type.name != "STRING")
        if "--" in non_string_sql or "/*" in non_string_sql or "*/" in non_string_sql:
            raise SQLValidationError("SQL comments are not allowed in read-only queries.")

    # Reject multiple statements at token level (semicolons outside string literals)
    for tok in tokens:
        if tok.token_type.name == "SEMICOLON":
            raise SQLValidationError("Multiple SQL statements are not allowed.")

    try:
        parsed_list = sqlglot.parse(stripped, read="sqlite")
    except Exception as exc:
        raise SQLValidationError(f"Failed to parse SQL: {exc}") from exc

    if len(parsed_list) != 1 or parsed_list[0] is None:
        raise SQLValidationError("Exactly one SQL statement is required.")

    ast = parsed_list[0]
    if not isinstance(ast, exp.Select):
        raise SQLValidationError(
            f"Only SELECT statements are allowed; got {type(ast).__name__}."
        )

    for node in ast.walk():
        if getattr(node, "comments", None):
            raise SQLValidationError("SQL comments are not allowed in read-only queries.")
        if FORBIDDEN_NODE_TYPES and isinstance(node, FORBIDDEN_NODE_TYPES):
            raise SQLValidationError(f"Forbidden SQL construct: {type(node).__name__}.")
        if isinstance(node, exp.Into):
            raise SQLValidationError("SELECT ... INTO is not allowed.")
        if isinstance(node, (exp.Anonymous, exp.Func)):
            fname = (node.name or "").lower()
            if fname in FORBIDDEN_FUNCTIONS:
                raise SQLValidationError(f"Forbidden SQL function: {fname}.")
        if isinstance(node, exp.Identifier) and node.name.upper() in FORBIDDEN_KEYWORDS:
            # Allow column aliases only? Safer to check Command/non-select; identifiers like 'update' shouldn't block unless command
            pass

    # Enforce LIMIT <= max_limit
    existing_limit = ast.args.get("limit")
    if existing_limit is None:
        ast = ast.limit(default_limit)
    else:
        limit_expr = existing_limit.expression
        if isinstance(limit_expr, exp.Literal) and limit_expr.is_int:
            val = int(limit_expr.this)
            if val <= 0:
                raise SQLValidationError("LIMIT must be positive.")
            if val > max_limit:
                ast = ast.limit(max_limit)
        else:
            ast = ast.limit(max_limit)

    return ast.sql(dialect="sqlite")
