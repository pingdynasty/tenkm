#!/usr/bin/env python3
"""Bring a 10km loop.db from schema version 2 to version 3, on a copy of a loop.

    python3 tools/migrate_v2_v3.py LOOP_DB [--verify MSM_PY]

10km never shipped this step (versions 0.2.2 and later read only version 3), so
the demo build has its own. Only the sessions table changed between the two:

- created_at becomes started_at;
- updated_at becomes ended_at, null while the session is active;
- new columns kind, closed (0), cost_usd, credits and agent_log (null);
- status may also be 'cancelled'.

The rows are copied into the version 3 table, then user_version is set to 3, in
one transaction. It refuses a database that isn't version 2, or whose sessions
table isn't version 2's. --verify compares every table, after the migration,
with the SCHEMA of a 10km 0.3 msm.py, e.g. `git show v0.3.0:tenkm/msm.py` in a
10km checkout, saved to a file. Standard library only.
"""
import argparse
import ast
import re
import sqlite3
import sys

V2_SESSIONS = ['name', 'role', 'cycle', 'status', 'handle', 'working_directory', 'created_at', 'updated_at']

# 10km 0.3.0's sessions table (tenkm/msm.py, SCHEMA).
V3_SESSIONS = """CREATE TABLE sessions (
  name TEXT PRIMARY KEY,
  role TEXT NOT NULL CHECK (role IN ('planner','worker','curator','auditor','operator')),
  cycle INTEGER,
  status TEXT NOT NULL CHECK (status IN ('active','done','expired','cancelled')),
  handle TEXT,
  working_directory TEXT,
  kind TEXT CHECK (kind IN ('one_shot','interactive')),
  started_at TEXT NOT NULL,
  ended_at TEXT,
  closed INTEGER NOT NULL DEFAULT 0,
  cost_usd REAL,
  credits REAL,
  agent_log TEXT)"""

COPY = """INSERT INTO sessions (name, role, cycle, status, handle, working_directory, kind,
  started_at, ended_at, closed, cost_usd, credits, agent_log)
SELECT name, role, cycle, status, handle, working_directory, NULL,
  created_at, CASE WHEN status = 'active' THEN NULL ELSE updated_at END, 0, NULL, NULL, NULL
FROM sessions_v2"""


def norm(sql):
    return re.sub(r'\s+', ' ', sql or '').strip()


def tables(db):
    return {n: norm(s) for n, s in db.execute(
        "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")}


def schema_of(msm_py):
    """The tables of the SCHEMA string in a 10km msm.py, as an empty database makes them."""
    with open(msm_py, encoding='utf-8') as f:
        tree = ast.parse(f.read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, 'id', None) == 'SCHEMA' for t in node.targets):
            db = sqlite3.connect(':memory:')
            db.executescript(ast.literal_eval(node.value))
            return tables(db)
    sys.exit(f'migrate: no SCHEMA in {msm_py}')


def main(argv=None):
    ap = argparse.ArgumentParser(description='Migrate a 10km loop.db from schema 2 to 3.')
    ap.add_argument('db', metavar='LOOP_DB')
    ap.add_argument('--verify', metavar='MSM_PY', help="a 10km 0.3 tenkm/msm.py to compare the result with")
    a = ap.parse_args(argv)
    db = sqlite3.connect(a.db, isolation_level=None)
    version = db.execute('PRAGMA user_version').fetchone()[0]
    if version != 2:
        sys.exit(f'migrate: {a.db} is schema version {version}, not 2')
    cols = [c[1] for c in db.execute('PRAGMA table_info(sessions)')]
    if cols != V2_SESSIONS:
        sys.exit(f"migrate: sessions has columns {', '.join(cols)}, not version 2's")
    before = db.execute('SELECT count(*) FROM sessions').fetchone()[0]
    db.execute('BEGIN EXCLUSIVE')
    try:
        db.execute('ALTER TABLE sessions RENAME TO sessions_v2')
        db.execute(V3_SESSIONS)
        db.execute(COPY)
        db.execute('DROP TABLE sessions_v2')
        db.execute('PRAGMA user_version = 3')
        after = db.execute('SELECT count(*) FROM sessions').fetchone()[0]
        if after != before:
            raise sqlite3.DatabaseError(f'{before} sessions before, {after} after')
        check = db.execute('PRAGMA integrity_check').fetchone()[0]
        if check != 'ok':
            raise sqlite3.DatabaseError(f'integrity check: {check}')
        db.execute('COMMIT')
    except Exception as e:
        db.execute('ROLLBACK')
        sys.exit(f'migrate: rolled back, database unchanged: {e}')
    print(f'migrate: {a.db}: schema 2 -> 3, {after} session(s)')
    if a.verify:
        want, got = schema_of(a.verify), tables(db)
        diff = sorted(t for t in set(want) | set(got) if want.get(t) != got.get(t))
        if diff:
            sys.exit(f"migrate: tables differ from {a.verify}: {', '.join(diff)}")
        print(f'migrate: every table matches {a.verify}')
    db.close()


if __name__ == '__main__':
    main()
