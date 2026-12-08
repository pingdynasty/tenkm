#!/usr/bin/env python3
"""The demo's two changes to the ported copy of a loop, after the backfill.

    python3 tools/demo_fixups.py LOOP_ROOT --at TIME [--rename-user OLD=NEW] [--pid PID]

--rename-user  renames an operator's sessions, operator-OLD-<suffix> to operator-NEW-<suffix>,
               everywhere the copy has them: every text column of loop.db (the sessions'
               names and working directories, the session columns of tasks, cycles and
               issues, issue texts, reports) and .10km/actions.log and usage.jsonl; and mtv's
               signature on the operator's answers, "(by OLD via mtv)", in loop.db. Nothing
               else named OLD changes (not the paths of the operator's home directory, which
               build.py scrubs). It refuses when a new name is already taken.
--at           writes .10km/dispatch.json, 10km's dispatcher heartbeat (dispatch.py's
               record_heartbeat), as a pass that started and finished at TIME with result ok:
               the copy lost the loop's own, and the dashboard shows the last pass.
--pid          the pass's process id (default 82659, the old demo's).

Safe to rerun. Standard library only.
"""
import argparse
import json
import os
import re
import sqlite3
import sys


def q(ident):
    return '"' + ident.replace('"', '""') + '"'


def rename(root, old, new):
    dot = os.path.join(root, '.10km')
    name = re.compile(rf'\boperator-{re.escape(old)}-(?=[a-z0-9]{{8}}\b)')
    sign = re.compile(rf'\(by {re.escape(old)} via mtv\)')

    def sub(text):
        return sign.sub(f'(by {new} via mtv)', name.sub(f'operator-{new}-', text))

    db = sqlite3.connect(os.path.join(dot, 'loop.db'), isolation_level=None, timeout=30)
    have = {r[0] for r in db.execute('SELECT name FROM sessions')}
    clash = sorted(n for n in have if name.match(n) and sub(n) in have)
    if clash:
        sys.exit(f"demo_fixups: {', '.join(sub(n) for n in clash)} already in loop.db")
    changed = 0
    db.execute('BEGIN IMMEDIATE')
    try:
        tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                           "AND name NOT LIKE 'sqlite_%'")]
        for t in tables:
            cols = [c[1] for c in db.execute(f'PRAGMA table_info({q(t)})') if c[2].upper() == 'TEXT']
            for rowid, *vals in db.execute(f'SELECT rowid, {", ".join(q(c) for c in cols)} FROM {q(t)}').fetchall():
                upd = {c: sub(v) for c, v in zip(cols, vals) if isinstance(v, str) and sub(v) != v}
                if upd:
                    db.execute(f'UPDATE {q(t)} SET {", ".join(q(c) + " = ?" for c in upd)} WHERE rowid = ?',
                               [*upd.values(), rowid])
                    changed += 1
        db.execute('COMMIT')
    except Exception as e:
        db.execute('ROLLBACK')
        sys.exit(f'demo_fixups: rolled back, loop.db unchanged: {e}')
    db.close()
    lines = 0
    for fn in ('actions.log', 'usage.jsonl'):
        path = os.path.join(dot, fn)
        if not os.path.exists(path):
            continue
        with open(path, encoding='utf-8') as f:
            text = f.read()
        out = name.sub(f'operator-{new}-', text)
        if out != text:
            lines += sum(1 for a, b in zip(text.splitlines(), out.splitlines()) if a != b)
            with open(path + '.new', 'w', encoding='utf-8') as f:
                f.write(out)
            os.replace(path + '.new', path)
    print(f'demo_fixups: operator {old} -> {new}: {changed} loop.db row(s), {lines} log line(s)')


def heartbeat(root, at, pid):
    path = os.path.join(root, '.10km', 'dispatch.json')
    with open(path + '.new', 'w', encoding='utf-8') as f:
        json.dump({'started_at': at, 'finished_at': at, 'pid': pid, 'result': 'ok'}, f)
    os.replace(path + '.new', path)
    print(f'demo_fixups: {path}: a pass at {at}, ok')


def main(argv=None):
    ap = argparse.ArgumentParser(description="The demo's changes to the ported copy of a loop.")
    ap.add_argument('root', metavar='LOOP_ROOT')
    ap.add_argument('--at', required=True, help='the frozen time, e.g. 2026-11-23T15:30:52Z')
    ap.add_argument('--rename-user', metavar='OLD=NEW', help="rename an operator's sessions and signature")
    ap.add_argument('--pid', type=int, default=82659, help="the dispatcher pass's pid")
    a = ap.parse_args(argv)
    if not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', a.at):
        sys.exit(f'demo_fixups: --at {a.at!r} is not a UTC time like 2026-11-23T15:30:52Z')
    if a.rename_user:
        old, _, new = a.rename_user.partition('=')
        if not (re.fullmatch(r'[a-z0-9]+', old or '') and re.fullmatch(r'[a-z0-9]+', new or '')) or old == new:
            sys.exit(f'demo_fixups: --rename-user {a.rename_user!r} is not OLD=NEW (lower-case letters and digits)')
        rename(os.path.abspath(a.root), old, new)
    heartbeat(os.path.abspath(a.root), a.at, a.pid)


if __name__ == '__main__':
    main()
