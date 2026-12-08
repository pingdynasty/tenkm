#!/usr/bin/env python3
"""Add back the sessions an old 10km deleted, on a copy of a loop, from its logs.

    python3 tools/backfill_sessions.py LOOP_ROOT --root-as PATH [--until TIME] [--dry-run]

A 10km on schema 2 deleted a session's row when the session was removed; schema
3 and later keep it, closed. For the demo, this adds one closed row per session
that LOOP_ROOT's .10km/actions.log created and loop.db no longer has:

- role, cycle and started_at from its `session create` line;
- status done or expired, and ended_at, from its `session done` or `session expired` line;
- closed = 1 from its `session remove` line, which also sets ended_at if neither of those
  did; a session removed without done or expired is cancelled;
- cost_usd: the sum of its runs' total_cost_usd in .10km/usage.jsonl, credits the sum of
  their credits; null when no run gives one;
- working_directory: PATH/<name>, PATH being the loop root the session ran in (the
  original's, not the copy's); handle, kind and agent_log stay null.

Sessions already in loop.db are left alone, so it can run again. --until (a UTC time
like 2026-11-23T15:30:52Z) ignores log lines after it: only sessions created at or
before it are added. Needs loop.db at schema 3 or later. Standard library only.
"""
import argparse
import json
import math
import os
import sqlite3
import sys

COLUMNS = ['name', 'role', 'cycle', 'status', 'handle', 'working_directory', 'kind', 'started_at',
           'ended_at', 'closed', 'cost_usd', 'credits', 'agent_log']
ROLES = ('planner', 'worker', 'curator', 'auditor', 'operator')


def lines(path, key, until):
    """The JSON objects of a JSON-lines file whose `key` time is at or before until."""
    with open(path, encoding='utf-8') as f:
        for n, line in enumerate(f, 1):
            try:
                r = json.loads(line)
            except ValueError:
                print(f'backfill: {path}:{n}: not JSON, skipped', file=sys.stderr)
                continue
            # 10km writes UTC times as ...Z, all one length, so they compare as strings.
            if isinstance(r, dict) and isinstance(r.get(key), str) and (not until or r[key] <= until):
                yield r


def number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def rows(root, root_as, have, until):
    dot = os.path.join(root, '.10km')
    s = {}
    for a in lines(os.path.join(dot, 'actions.log'), 'at', until):
        cmd, name = a.get('command'), a.get('name')
        if not isinstance(name, str) or cmd not in ('session create', 'session done',
                                                    'session expired', 'session remove'):
            continue
        if cmd == 'session create':
            if name in s:
                sys.exit(f'backfill: {name} is created twice in the action log')
            s[name] = {'role': a.get('role'), 'cycle': a.get('cycle'), 'started_at': a['at'],
                       'status': None, 'ended_at': None, 'removed': None, 'cost': None, 'credits': None}
            continue
        e = s.get(name)
        if e is None:
            continue                    # created before the log began: nothing to start it from
        if cmd == 'session remove':
            e['removed'] = e['removed'] or a['at']
        elif e['status'] is None:
            e['status'], e['ended_at'] = cmd.split()[1], a['at']
    for u in lines(os.path.join(dot, 'usage.jsonl'), 'recorded_at', until):
        e = s.get(u.get('session'))
        if e is None:
            continue
        for k, field in (('cost', 'total_cost_usd'), ('credits', 'credits')):
            if number(u.get(field)):
                e[k] = (e[k] or 0) + u[field]
    out, skipped = [], []
    for name, e in sorted(s.items(), key=lambda x: (x[1]['started_at'], x[0])):
        if name in have:
            continue
        if e['role'] not in ROLES:
            sys.exit(f"backfill: {name} has role {e['role']!r}")
        if e['removed'] is None:
            skipped.append(name)        # never removed, yet not in loop.db: the log doesn't say what it is
            continue
        out.append({'name': name, 'role': e['role'], 'cycle': e['cycle'], 'status': e['status'] or 'cancelled',
                    'handle': None, 'working_directory': f'{root_as.rstrip("/")}/{name}', 'kind': None,
                    'started_at': e['started_at'], 'ended_at': e['ended_at'] or e['removed'], 'closed': 1,
                    'cost_usd': e['cost'], 'credits': e['credits'], 'agent_log': None})
    return out, skipped


def main(argv=None):
    ap = argparse.ArgumentParser(description='Add back the sessions an old 10km deleted, from the logs.')
    ap.add_argument('root', metavar='LOOP_ROOT')
    ap.add_argument('--root-as', required=True, help='the loop root the sessions ran in (for working_directory)')
    ap.add_argument('--until', help='ignore log lines after this UTC time, e.g. 2026-11-23T15:30:52Z')
    ap.add_argument('--dry-run', action='store_true', help='say what would be added; change nothing')
    a = ap.parse_args(argv)
    if a.until and (len(a.until) != 20 or not a.until.endswith('Z')):
        sys.exit(f'backfill: --until {a.until!r} is not a UTC time like 2026-11-23T15:30:52Z')
    db = sqlite3.connect(os.path.join(a.root, '.10km', 'loop.db'), isolation_level=None, timeout=30)
    version = db.execute('PRAGMA user_version').fetchone()[0]
    cols = [c[1] for c in db.execute('PRAGMA table_info(sessions)')]
    if version < 3 or any(c not in cols for c in COLUMNS):
        sys.exit(f'backfill: loop.db is schema {version}; migrate it to 3 or later first')
    have = {r[0] for r in db.execute('SELECT name FROM sessions')}
    new, skipped = rows(os.path.abspath(a.root), a.root_as, have, a.until)
    for n in skipped:
        print(f'backfill: {n}: created but never removed, and not in loop.db: skipped', file=sys.stderr)
    by = {}
    for r in new:
        by[r['status']] = by.get(r['status'], 0) + 1
    print(f"backfill: {len(new)} session(s) to add ({', '.join(f'{v} {k}' for k, v in sorted(by.items())) or 'none'}); "
          f'{len(have)} already in loop.db')
    if a.dry_run or not new:
        return
    db.execute('BEGIN IMMEDIATE')
    try:
        db.executemany(f"INSERT INTO sessions ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})",
                       [[r[c] for c in COLUMNS] for r in new])
        db.execute('COMMIT')
    except Exception as e:
        db.execute('ROLLBACK')
        sys.exit(f'backfill: rolled back, database unchanged: {e}')
    db.close()


if __name__ == '__main__':
    main()
