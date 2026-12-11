"""只读数据库探查与 SQL 试跑（支持个人版内置 FRDemo SQLite 及四方言降级）。"""
from __future__ import annotations

import contextlib
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from .config import Settings

ALLOWED_HEAD = re.compile(r"^\s*(select|with|show|describe|explain|pragma)\b", re.I)
FORBIDDEN_SQL = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|merge|grant|revoke|"
    r"exec|execute|call|commit|rollback|attach|detach|vacuum|reindex|replace)\b",
    re.I,
)

DIALECT_SQL_BANK: dict[str, dict[str, str]] = {
    "mysql": {
        "tables": (
            "SELECT table_schema, table_name, table_type, table_comment, table_rows\n"
            "FROM information_schema.tables\n"
            "WHERE table_schema = '<DB_NAME>'\n"
            "ORDER BY table_type, table_name;"
        ),
        "columns": (
            "SELECT table_name, ordinal_position, column_name, data_type,\n"
            "       character_maximum_length, numeric_precision, numeric_scale,\n"
            "       is_nullable, column_default, column_comment\n"
            "FROM information_schema.columns\n"
            "WHERE table_schema = '<DB_NAME>'\n"
            "ORDER BY table_name, ordinal_position;"
        ),
        "indexes": (
            "SELECT table_name, index_name, non_unique,\n"
            "       GROUP_CONCAT(column_name ORDER BY seq_in_index) AS index_columns\n"
            "FROM information_schema.statistics\n"
            "WHERE table_schema = '<DB_NAME>'\n"
            "GROUP BY table_name, index_name, non_unique;"
        ),
        "relations": (
            "SELECT table_name, column_name, referenced_table_name, referenced_column_name\n"
            "FROM information_schema.key_column_usage\n"
            "WHERE table_schema = '<DB_NAME>' AND referenced_table_name IS NOT NULL;"
        ),
    },
    "sqlserver": {
        "tables": (
            "SELECT s.name AS schema_name, t.name AS table_name, t.type_desc, SUM(p.rows) AS approx_rows\n"
            "FROM sys.tables t\n"
            "JOIN sys.schemas s ON t.schema_id = s.schema_id\n"
            "JOIN sys.partitions p ON t.object_id = p.object_id AND p.index_id IN (0, 1)\n"
            "GROUP BY s.name, t.name, t.type_desc\n"
            "ORDER BY s.name, t.name;"
        ),
        "columns": (
            "SELECT s.name AS schema_name, t.name AS table_name, c.column_id,\n"
            "       c.name AS column_name, ty.name AS data_type,\n"
            "       c.max_length, c.precision, c.scale, c.is_nullable, c.is_identity\n"
            "FROM sys.columns c\n"
            "JOIN sys.tables t ON c.object_id = t.object_id\n"
            "JOIN sys.schemas s ON t.schema_id = s.schema_id\n"
            "JOIN sys.types ty ON c.user_type_id = ty.user_type_id\n"
            "ORDER BY s.name, t.name, c.column_id;"
        ),
        "indexes": (
            "SELECT t.name AS table_name, i.name AS index_name, i.is_unique,\n"
            "       STRING_AGG(c.name, ', ') WITHIN GROUP (ORDER BY ic.key_ordinal) AS index_columns\n"
            "FROM sys.indexes i\n"
            "JOIN sys.tables t ON i.object_id = t.object_id\n"
            "JOIN sys.index_columns ic ON i.object_id = ic.object_id AND i.index_id = ic.index_id\n"
            "JOIN sys.columns c ON ic.object_id = c.object_id AND ic.column_id = c.column_id\n"
            "WHERE i.name IS NOT NULL\n"
            "GROUP BY t.name, i.name, i.is_unique;"
        ),
        "relations": (
            "SELECT fk.name AS constraint_name, tp.name AS parent_table, cp.name AS parent_column,\n"
            "       tr.name AS referenced_table, cr.name AS referenced_column\n"
            "FROM sys.foreign_keys fk\n"
            "JOIN sys.tables tp ON fk.parent_object_id = tp.object_id\n"
            "JOIN sys.tables tr ON fk.referenced_object_id = tr.object_id\n"
            "JOIN sys.foreign_key_columns fkc ON fk.object_id = fkc.constraint_object_id\n"
            "JOIN sys.columns cp ON fkc.parent_object_id = cp.object_id AND fkc.parent_column_id = cp.column_id\n"
            "JOIN sys.columns cr ON fkc.referenced_object_id = cr.object_id AND fkc.referenced_column_id = cr.column_id;"
        ),
    },
    "oracle": {
        "tables": "SELECT owner, table_name, num_rows, last_analyzed FROM all_tables WHERE owner = '<DB_SCHEMA>' ORDER BY table_name;",
        "columns": (
            "SELECT owner, table_name, column_id, column_name, data_type, data_length, data_precision, data_scale, nullable\n"
            "FROM all_tab_columns WHERE owner = '<DB_SCHEMA>' ORDER BY table_name, column_id;"
        ),
        "indexes": (
            "SELECT a.table_name, a.constraint_type, a.constraint_name,\n"
            "       LISTAGG(b.column_name, ', ') WITHIN GROUP (ORDER BY b.position) AS constraint_columns\n"
            "FROM all_constraints a\n"
            "JOIN all_cons_columns b ON a.constraint_name = b.constraint_name AND a.owner = b.owner\n"
            "WHERE a.owner = '<DB_SCHEMA>' AND a.constraint_type IN ('P', 'U', 'R')\n"
            "GROUP BY a.table_name, a.constraint_type, a.constraint_name;"
        ),
        "relations": (
            "SELECT a.table_name, a.constraint_name, r.table_name AS referenced_table,\n"
            "       LISTAGG(b.column_name, ', ') WITHIN GROUP (ORDER BY b.position) AS fk_columns\n"
            "FROM all_constraints a\n"
            "JOIN all_cons_columns b ON a.constraint_name = b.constraint_name AND a.owner = b.owner\n"
            "LEFT JOIN all_constraints r ON a.r_constraint_name = r.constraint_name AND a.r_owner = r.owner\n"
            "WHERE a.owner = '<DB_SCHEMA>' AND a.constraint_type = 'R'\n"
            "GROUP BY a.table_name, a.constraint_name, r.table_name;"
        ),
    },
    "postgresql": {
        "tables": (
            "SELECT table_schema, table_name, table_type FROM information_schema.tables\n"
            "WHERE table_schema NOT IN ('pg_catalog', 'information_schema') ORDER BY table_schema, table_name;"
        ),
        "columns": (
            "SELECT table_schema, table_name, ordinal_position, column_name, data_type, is_nullable, column_default\n"
            "FROM information_schema.columns\n"
            "WHERE table_schema NOT IN ('pg_catalog', 'information_schema') ORDER BY table_schema, table_name, ordinal_position;"
        ),
        "indexes": "SELECT schemaname, tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = '<DB_SCHEMA>';",
        "relations": (
            "SELECT tc.table_name, kcu.column_name, ccu.table_name AS referenced_table, ccu.column_name AS referenced_column\n"
            "FROM information_schema.table_constraints tc\n"
            "JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name\n"
            "JOIN information_schema.constraint_column_usage ccu ON tc.constraint_name = ccu.constraint_name\n"
            "WHERE tc.constraint_type = 'FOREIGN KEY' AND tc.table_schema = '<DB_SCHEMA>';"
        ),
    },
}


def strip_comments(sql: str) -> str:
    no_block = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    return re.sub(r"--[^\n]*", " ", no_block).strip()


def assert_readonly(sql: str) -> str:
    cleaned = strip_comments(sql).rstrip().rstrip(";").strip()
    if not cleaned:
        raise ValueError("SQL 不能为空")
    if not ALLOWED_HEAD.match(cleaned):
        raise ValueError("拒绝执行：只允许 SELECT/WITH/SHOW/DESCRIBE/EXPLAIN/PRAGMA 只读语句")
    if ";" in cleaned:
        raise ValueError("拒绝执行：禁止多语句拼接")
    if FORBIDDEN_SQL.search(cleaned):
        raise ValueError("拒绝执行：检测到 DDL/DML 或写操作关键字")
    return cleaned


def _connect_sqlite_ro(db_path: Path | None) -> sqlite3.Connection:
    if db_path is None:
        raise FileNotFoundError("未配置 FR_DEMO_DB 或 FR_HOME，无法连接 SQLite")
    if not db_path.is_file():
        raise FileNotFoundError(f"SQLite 数据库文件不存在: {db_path}")
    uri = db_path.resolve().as_uri() + "?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=5.0)


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _probe_sqlite(
    db_path: Path,
    action: str,
    table: str | None = None,
    date_column: str | None = None,
    probe_start: str | None = None,
    probe_end: str | None = None,
) -> dict[str, Any]:
    with contextlib.closing(_connect_sqlite_ro(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        if action == "tables":
            rows = cur.execute(
                "SELECT name AS table_name, type AS table_type "
                "FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' "
                "ORDER BY type, name"
            ).fetchall()
            items = []
            for r in rows:
                tname = r["table_name"]
                cnt = cur.execute(f"SELECT COUNT(*) FROM {_quote_ident(tname)}").fetchone()[0]
                items.append({"table_name": tname, "table_type": r["table_type"], "exact_rows": cnt})
            return {"mode": "sqlite_readonly", "db_file": db_path.name, "action": action, "rows": items}

        if not table:
            raise ValueError(f"action='{action}' 必须提供 table 参数")
        exists = cur.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') AND name = ?",
            (table,),
        ).fetchone()
        if not exists:
            raise ValueError(f"表或视图不存在: {table}")

        q_table = _quote_ident(table)
        if action == "columns":
            rows = [dict(r) for r in cur.execute(f"PRAGMA table_info({q_table})").fetchall()]
            return {"mode": "sqlite_readonly", "db_file": db_path.name, "table": table, "action": action, "rows": rows}

        if action == "indexes":
            idx_list = [dict(r) for r in cur.execute(f"PRAGMA index_list({q_table})").fetchall()]
            for idx in idx_list:
                cols = [dict(c) for c in cur.execute(f"PRAGMA index_info({_quote_ident(idx['name'])})").fetchall()]
                idx["columns"] = [c["name"] for c in cols]
            return {"mode": "sqlite_readonly", "db_file": db_path.name, "table": table, "action": action, "rows": idx_list}

        if action == "relations":
            rows = [dict(r) for r in cur.execute(f"PRAGMA foreign_key_list({q_table})").fetchall()]
            return {"mode": "sqlite_readonly", "db_file": db_path.name, "table": table, "action": action, "rows": rows}

        if action == "profile":
            total = cur.execute(f"SELECT COUNT(*) FROM {q_table}").fetchone()[0]
            cols_info = [dict(r) for r in cur.execute(f"PRAGMA table_info({q_table})").fetchall()]
            sample_rows = [dict(r) for r in cur.execute(f"SELECT * FROM {q_table} LIMIT 5").fetchall()]
            date_range = None
            if date_column:
                valid_cols = {c["name"] for c in cols_info}
                if date_column not in valid_cols:
                    raise ValueError(f"列不存在: {date_column}")
                q_dc = _quote_ident(date_column)
                where_parts = []
                bind: list[Any] = []
                if probe_start:
                    where_parts.append(f"{q_dc} >= ?")
                    bind.append(probe_start)
                if probe_end:
                    where_parts.append(f"{q_dc} < ?")
                    bind.append(probe_end)
                where_sql = ("WHERE " + " AND ".join(where_parts)) if where_parts else ""
                dr = cur.execute(
                    f"SELECT COUNT(*) AS cnt, MIN({q_dc}) AS min_date, MAX({q_dc}) AS max_date "
                    f"FROM {q_table} {where_sql}",
                    bind,
                ).fetchone()
                date_range = dict(dr)
            return {
                "mode": "sqlite_readonly",
                "db_file": db_path.name,
                "table": table,
                "action": action,
                "total_rows": total,
                "columns_count": len(cols_info),
                "date_range": date_range,
                "sample_rows": sample_rows,
            }

        raise ValueError(f"不支持的 action: {action}")


def probe_database(
    *,
    dialect: str = "sqlite",
    action: str = "tables",
    schema: str | None = None,
    table: str | None = None,
    date_column: str | None = None,
    probe_start: str | None = None,
    probe_end: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    cfg = settings or Settings.load()
    d = dialect.lower().strip()
    if d == "sqlite":
        return _probe_sqlite(
            cfg.demo_db,
            action,
            table=table,
            date_column=date_column,
            probe_start=probe_start,
            probe_end=probe_end,
        )

    if d not in DIALECT_SQL_BANK:
        raise ValueError(f"不支持的方言: {dialect}（可选 sqlite/mysql/sqlserver/oracle/postgresql）")

    # 外部库若配了 FR_READONLY_DSN 且 sqlalchemy 可用，则只读执行；否则降级输出 SQL
    dsn = cfg.readonly_dsn
    if dsn and action in DIALECT_SQL_BANK[d]:
        try:
            from sqlalchemy import create_engine, text as sa_text

            sql = DIALECT_SQL_BANK[d][action]
            sql = sql.replace("<DB_NAME>", schema or "<DB_NAME>").replace("<DB_SCHEMA>", schema or "<DB_SCHEMA>")
            if "<DB_NAME>" not in sql and "<DB_SCHEMA>" not in sql:
                assert_readonly(sql)
                engine = create_engine(dsn)
                try:
                    with engine.connect() as conn:
                        res = conn.execute(sa_text(sql.rstrip(";")))
                        rows = [dict(r._mapping) for r in res.fetchmany(200)]
                    return {"mode": "sqlalchemy_readonly", "dialect": d, "action": action, "rows": rows}
                finally:
                    engine.dispose()
        except ImportError:
            pass
        except Exception as exc:
            msg = re.sub(r"://[^\s]+", "://<REDACTED>", str(exc).splitlines()[0])
            return {
                "mode": "degraded_sql",
                "dialect": d,
                "action": action,
                "warning": f"只读连接执行失败（{msg}），已降级为输出探查 SQL",
                "sql": DIALECT_SQL_BANK[d].get(action, ""),
            }

    if action == "profile":
        sql = (
            "SELECT COUNT(*) AS total_rows, COUNT(DISTINCT <dimension_column>) AS dim_cardinality,\n"
            "       SUM(CASE WHEN <measure_column> IS NULL THEN 1 ELSE 0 END) AS null_measure_rows,\n"
            f"       MIN({date_column or '<date_column>'}) AS min_date, MAX({date_column or '<date_column>'}) AS max_date\n"
            f"FROM {table or '<TABLE_NAME>'}\n"
            f"WHERE {date_column or '<date_column>'} >= '{probe_start or '<PROBE_START>'}'\n"
            f"  AND {date_column or '<date_column>'} <  '{probe_end or '<PROBE_END>'}';"
        )
    else:
        sql = DIALECT_SQL_BANK[d][action]
        if schema:
            sql = sql.replace("<DB_NAME>", schema).replace("<DB_SCHEMA>", schema)

    return {
        "mode": "degraded_sql",
        "dialect": d,
        "action": action,
        "note": "未配置 FR_READONLY_DSN 或未指定 schema，已降级返回只读探查 SQL（零凭据落盘）",
        "sql": sql,
    }


def _substitute_test_params(sql: str, params: dict[str, Any] | None) -> str:
    if not params:
        return sql
    out = sql
    for k, v in params.items():
        safe_v = str(v).replace("'", "''")
        out = out.replace(f"${{{k}}}", safe_v)
    return out


def dry_run_sql(
    sql: str,
    *,
    params: dict[str, Any] | None = None,
    limit: int = 20,
    dialect: str = "sqlite",
    settings: Settings | None = None,
) -> dict[str, Any]:
    """在只读库试跑 SELECT/WITH SQL（强制限制返回 <= 50 行）。"""
    cfg = settings or Settings.load()
    safe_limit = max(1, min(int(limit), 50))
    rendered = _substitute_test_params(sql, params)
    cleaned = assert_readonly(rendered)

    d = dialect.lower().strip()
    if d == "sqlite":
        wrapped = f"SELECT * FROM (\n{cleaned}\n) AS _fr_dry LIMIT {safe_limit}"
        t0 = time.perf_counter()
        with contextlib.closing(_connect_sqlite_ro(cfg.demo_db)) as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.execute(wrapped)
            rows = [dict(r) for r in cur.fetchall()]
            cols = [desc[0] for desc in (cur.description or [])]
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        return {
            "mode": "sqlite_readonly",
            "db_file": cfg.demo_db.name if cfg.demo_db else "",
            "limit": safe_limit,
            "columns": cols,
            "row_count": len(rows),
            "rows": rows,
            "elapsed_ms": elapsed_ms,
        }

    if not cfg.readonly_dsn:
        raise ValueError("外部方言试跑需要配置环境变量 FR_READONLY_DSN")
    from sqlalchemy import create_engine, text as sa_text

    if d == "sqlserver":
        wrapped = f"SELECT TOP ({safe_limit}) * FROM (\n{cleaned}\n) AS _fr_dry"
    elif d == "oracle":
        wrapped = f"SELECT * FROM (\n{cleaned}\n) FETCH FIRST {safe_limit} ROWS ONLY"
    else:
        wrapped = f"SELECT * FROM (\n{cleaned}\n) AS _fr_dry LIMIT {safe_limit}"

    t0 = time.perf_counter()
    engine = create_engine(cfg.readonly_dsn)
    try:
        with engine.connect() as conn:
            res = conn.execute(sa_text(wrapped))
            rows = [dict(r._mapping) for r in res.fetchmany(safe_limit)]
            cols = list(res.keys())
    finally:
        engine.dispose()
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "mode": "sqlalchemy_readonly",
        "dialect": d,
        "limit": safe_limit,
        "columns": cols,
        "row_count": len(rows),
        "rows": rows,
        "elapsed_ms": elapsed_ms,
    }
