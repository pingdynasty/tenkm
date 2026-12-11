#!/usr/bin/env python3
"""Build the tenkm.org demo: a read-only snapshot of a 10km loop, shown in mtv.

    python3 build.py LOOP_ROOT [--mtv PATH] [--tenkm PATH] [--out DIR] [--name NAME]
                     [--root-as PATH] [--at TIME] [--no-demo-session] [--force]

LOOP_ROOT  a loop, or a copy of one (the folder holding .10km/ and central/).
--mtv      an mtv 0.6 checkout to take the page and the MCP client from (default:
           the installed mtv package).
--tenkm    the 10km checkout whose `bin/10km mcp` serves the loop, with LOOP_ROOT set
           (default: the loop's own central/loop); 10km 0.2 or later.
--out      the site folder to write demo/ into (default: this script's folder).
--name     loop name shown in the demo (default: LOOP_ROOT's folder name).
--root-as  the loop root as the demo shows it (default: ~/... under your home
           directory, else the folder's name), e.g. for a copy of a loop.
--at       the UTC time to stop the clock at, e.g. 2026-11-23T15:30:52Z (default: the
           loop's last activity in loop.db and usage.jsonl).
--no-demo-session  leave out the operator session build.py adds (DEMO ADDITION below).
--force    write the demo even if the secrets check finds something.

The snapshot is what mtv's server answers for the loop: build.py runs mtv's own
App on the loop's `10km mcp --read-only` (as `mtv --read-only` does), and
calls each API route the page can ask for. Every "now" is the moment the loop
stopped (--at to choose another): in mtv, which keeps no clock of its own for
the API's values, the page's Date is frozen (CLOCK below); in 10km, which has no
clock setting, the server and the `10km status` it runs start with a
sitecustomize.py (FREEZE below) on PYTHONPATH that sets time.time(),
datetime.now() and the like to that moment.

It never writes to the loop: the server is read-only and has no write tools, and
build.py reads loop.db read-only for the time the loop stopped. The output is
static files:

    demo/index.html     mtv's page, with a shim that answers its API from the snapshot
    demo/snapshot.js    every API response the page can ask for, precomputed
    demo/vendor/        mtv's bundled libraries and their licences

snapshot.js is a script, not JSON, so the demo also works opened from disk.
Standard library only.
"""
import argparse
import base64
import calendar
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.request import pathname2url

HERE = os.path.dirname(os.path.abspath(__file__))
DEMO = 'Demo: a read-only snapshot. Actions are off.'
NOW_ENV = 'TENKM_DEMO_NOW'


def load_mtv(repo):
    """Import mtv 0.6 (its loops and server modules) from a checkout, or the installed package."""
    if repo:
        pkg = os.path.join(os.path.abspath(os.path.expanduser(repo)), 'mtv')
        spec = importlib.util.spec_from_file_location('mtv', os.path.join(pkg, '__init__.py'),
                                                      submodule_search_locations=[pkg])
        mod = importlib.util.module_from_spec(spec)
        sys.modules['mtv'] = mod
        spec.loader.exec_module(mod)
    import mtv
    try:
        import mtv.loops
        import mtv.server
    except ImportError as e:
        sys.exit(f"build: mtv {getattr(mtv, '__version__', '?')} has no MCP client ({e}): build.py needs mtv 0.6")
    if not hasattr(mtv.server, 'App') or 3 not in getattr(mtv.server, 'STATUS_FORMATS', ()):
        sys.exit(f'build: mtv {mtv.__version__} has no server.App or status format 3: build.py needs mtv 0.6')
    return mtv, os.path.join(os.path.dirname(mtv.__file__), 'static')


def iso(t):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(t))


def epoch(s):
    try:
        return calendar.timegm(time.strptime(str(s)[:19], '%Y-%m-%dT%H:%M:%S'))
    except (ValueError, TypeError):
        return None


def stopped_at(root):
    """When the loop last did anything: the latest timestamp in loop.db (read-only) and usage.jsonl."""
    db = os.path.join(root, '.10km', 'loop.db')
    q = ["select updated_at t from loop", "select max(planned_at) t from cycles", "select max(curated_at) t from cycles",
         "select max(coalesce(curated_at, done_at, started_at, created_at)) t from tasks",
         "select max(coalesce(resolved_at, answered_at, created_at)) t from issues",
         "select max(created_at) t from audits", "select max(coalesce(ended_at, started_at)) t from sessions"]
    ts = []
    con = sqlite3.connect(f'file:{pathname2url(db)}?mode=ro', uri=True, timeout=10)
    try:
        for s in q:
            try:
                ts.append(epoch((con.execute(s).fetchone() or [None])[0]))
            except sqlite3.Error:
                pass
    finally:
        con.close()
    try:
        with open(os.path.join(root, '.10km', 'usage.jsonl'), encoding='utf-8') as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict):
                    ts.append(epoch(r.get('recorded_at')))
    except OSError:
        pass
    ts = [t for t in ts if t]
    return max(ts) if ts else time.time()


# 10km reads the clock with time.time() and datetime.now() and has no setting for it; this
# sitecustomize.py, on PYTHONPATH, stops the clock in the loop's `10km mcp` and in the
# `10km status --json` it runs (status.get) before 10km is imported. time.monotonic, which
# 10km's time-outs and waits use, keeps running. It then runs the sitecustomize it shadows
# (e.g. Homebrew Python's).
FREEZE = r"""# Written by tenkm.org's build.py: the clock stands still at $TENKM_DEMO_NOW (epoch seconds).
import os
import sys


def _freeze(T):
    import datetime as dt
    import time
    lt, gm, strf, ct, asc = time.localtime, time.gmtime, time.strftime, time.ctime, time.asctime
    time.time = lambda: T
    time.time_ns = lambda: int(T * 1e9)
    time.localtime = lambda s=None: lt(T if s is None else s)
    time.gmtime = lambda s=None: gm(T if s is None else s)
    time.strftime = lambda f, t=None: strf(f, lt(T) if t is None else t)
    time.ctime = lambda s=None: ct(T if s is None else s)
    time.asctime = lambda t=None: asc(lt(T) if t is None else t)

    class datetime(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(T, tz)

        @classmethod
        def utcnow(cls):
            return cls.fromtimestamp(T, dt.timezone.utc).replace(tzinfo=None)

        @classmethod
        def today(cls):
            return cls.fromtimestamp(T)

    datetime.__module__ = 'datetime'
    dt.datetime = datetime


if os.environ.get('TENKM_DEMO_NOW'):
    _freeze(float(os.environ['TENKM_DEMO_NOW']))

_here = os.path.dirname(os.path.abspath(__file__))
for _p in sys.path:
    _f = os.path.join(os.path.abspath(_p or '.'), 'sitecustomize.py')
    if os.path.dirname(_f) != _here and os.path.isfile(_f):
        import importlib.util
        _s = importlib.util.spec_from_file_location('_sitecustomize_shadowed', _f)
        _m = importlib.util.module_from_spec(_s)
        _s.loader.exec_module(_m)
        break
"""


def snapshot(mtv, root, tenkm, name, at, tmp):
    """Every API response the page can ask for, from mtv's App on `tenkm`'s `10km mcp --read-only`
    serving the loop at root (the loop's own central/loop when tenkm is None), with 10km's clock
    stopped at `at`."""
    clock = os.path.join(tmp, 'clock')
    os.makedirs(clock)
    with open(os.path.join(clock, 'sitecustomize.py'), 'w', encoding='utf-8') as f:
        f.write(FREEZE)
    # mtv's server environment (no LOOP_ROOT, MSM_DB, LOOP_SESSION ... of this shell), plus the clock.
    # With tenkm, LOOP_ROOT=root too.
    env = mtv.loops.server_env(root, tenkm or '')
    env.update({'PYTHONPATH': clock, NOW_ENV: repr(float(at))})
    env.pop('PYTHONSAFEPATH', None)
    loop = mtv.loops.Loop(name, name, root, tenkm=tenkm or '', read_only=True, env=env)
    app = mtv.server.App({'state_dir': os.path.join(tmp, 'state'), 'read_only': True}, [loop])
    try:
        return _snapshot(mtv, app, loop, at)
    finally:
        app.close()


def _snapshot(mtv, app, loop, at):
    NotFound = mtv.server.NotFound

    def get(path, **a):
        return app.route(loop, path, {k: str(v) for k, v in a.items()})

    def every(path):
        """All rows of a paged list (pages of the most the route gives)."""
        rows = []
        while True:
            p = get(path, offset=len(rows), limit=mtv.server.PAGE_MAX)
            rows += p['rows']
            if not p['rows'] or len(rows) >= p['total']:
                return dict(p, offset=0, rows=rows)

    status = app.status(loop)                   # first: it gives loop.version() its commit
    st = status.get('status')
    if not st:
        sys.exit(f"build: the loop's 10km gives no status.get ({status.get('err') or status.get('note')}): "
                 'it needs 10km 0.2 or later')
    if epoch(st.get('generated_at')) != int(at):
        sys.exit(f"build: the loop's 10km didn't stop its clock (status.get generated_at "
                 f"{st.get('generated_at')}, not {iso(at)}); see FREEZE in build.py")
    live = json.loads(app.live(loop)[0])

    def alive(s):                               # process checks mean nothing in a snapshot
        if isinstance(s, dict) and s.get('status') == 'active' and not s.get('closed'):
            s['alive'] = True
        return s
    for s in live['sessions']:
        alive(s)
    # A dispatcher record newer than the snapshot (a run-loop still passing over a stopped loop).
    passes = [live.get('dispatch') or {}, (st.get('dispatcher') or {}).get('last_pass') or {}]
    for d in passes:
        for k in ('started_at', 'finished_at'):
            if epoch(d.get(k)) and epoch(d[k]) > at:
                d[k] = iso(at)
    off = {'enabled': False, 'reason': DEMO}
    acts = live['actions']
    acts.update(off)
    for k, v in acts.items():                   # sessions, terminal, schedules, severity, update, create, budget
        if isinstance(v, dict) and 'enabled' in v:
            acts[k] = dict(v, **off)
    if isinstance(acts.get('update'), dict):
        acts['update']['fields'] = []

    # Loop health (mtv 0.6): the host monitor is the building machine's load and memory now,
    # not the loop's, so it stays out; gate failures only when the loop's evidence has some.
    features = live.setdefault('features', {})
    features['host'] = False
    gates = None
    if features.get('gates'):
        g = get('gates', pages=mtv.server.GATES_MAX // mtv.server.GATES_PAGE)
        if g.get('rows'):
            gates = {'all': g, 'cycle': {}, 'session': {}}
        else:
            features['gates'] = False

    cycles, issues, sessions = every('cycles'), every('issues'), every('sessions')
    for s in sessions['rows']:
        alive(s)
    timeline = get('timeline')
    if timeline.get('total', 0) > len(timeline.get('rows') or []):
        print(f"build: the timeline keeps the latest {len(timeline['rows'])} of {timeline['total']} sessions")
    schedules = get('schedules')
    cycle = {str(r['id']): get('cycle', id=r['id']) for r in cycles['rows']}
    issue = {r['id']: get('issue', id=r['id']) for r in issues['rows']}
    if gates:
        gates['cycle'] = {str(i): get('gates', cycle=i) for i in cycle}
    task_ids = [t['id'] for c in cycle.values() for t in c.get('tasks') or []]
    task = {i: get('task', id=i) for i in task_ids}
    names = {r['name'] for r in sessions['rows']} | {s['name'] for s in live['sessions']}
    names |= {u.get('session') for c in cycle.values() for u in c.get('usage') or []}
    names |= {c.get(k) for c in cycle.values() for k in ('planner_session', 'curator_session')}
    names |= {t.get('session') for t in task.values()} | {i.get('assigner_session') for i in issue.values()}
    names |= {r.get('n') for r in timeline.get('rows') or []}      # usage-only sessions without a cycle
    session, log, opsession = {}, {}, {}
    for n in sorted(x for x in names if isinstance(x, str) and mtv.server.SESSION_NAME.fullmatch(x)):
        try:
            session[n] = get('session', name=n)
        except NotFound:
            continue
        alive(session[n].get('session'))
        if gates:
            gates['session'][n] = get('gates', session=n)
        lg = get('log', session=n)
        if lg.get('exists'):
            log[n] = lg
        s, us = session[n].get('session'), session[n].get('usage') or []
        # The page's rule for an operator session: its record's role, else its last run's, else the name.
        role = s.get('role') if s else ((us[-1].get('role') if us else None) or ('operator' if n.startswith('operator-') else None))
        if role == 'operator':
            opsession[n] = app.op_session(loop, n, got=session[n])
    summary = app.summary()
    for e in summary:
        if e.get('error'):
            sys.exit(f"build: mtv can't read the loop: {e['error']}")
    return {
        'snapshot_at': at, 'mtv': mtv.__version__, 'live': live,
        'loops': {'version': mtv.__version__, 'loops': summary, 'actions': acts},
        'status': status, 'docs': get('docs'), 'schedules': schedules, 'gates': gates,
        'metrics': {b: get('metrics', by=b) for b in mtv.server.BUCKETS},
        'timeline': timeline,
        'cycles': cycles, 'issues': issues, 'sessions': sessions,
        'cycle': cycle, 'task': task, 'issue': issue,
        'session': session, 'log': log, 'opsession': opsession, 'opsessions': app.op_sessions(loop),
    }

# ---------------------------------------------------------------- demo addition (not loop data)
# DEMO ADDITION: an interactive operator session that never ran in the loop, added to the
# snapshot to show mtv's operator terminal. Operator `alice` opened it a little before the
# loop's stop time and typed an answer to an open operator escalation (DEMO_ESCALATION) that
# its agent hasn't acted on yet, so the escalation stays open. Every record the page reads
# for it is made here, in the shapes 10km 0.6 and mtv 0.6 give: the session row (loop.live,
# sessions.search, sessions.get), its operator-session page and dashboard row (mtv's
# /api/opsession, /api/opsessions), its worktrees, its timeline span, status.get's active
# session and its terminal.log (replayed through the shim). --no-demo-session leaves it out.
DEMO_USER = 'alice'
DEMO_SESSION = 'operator-alice-7q2mfk4d'
DEMO_ESCALATION = 'ESC11:'          # the open operator escalation it answers, by title prefix
                                    # (10km 0.4 and later number issues, and keep the titles' ESCn)
DEMO_AFTER = 60                     # it starts this long after the loop's last change before it
DEMO_TYPED = 'Encoders look good, close ESC11.'


def demo_terminal(name, shown, esc, state):
    """The session's terminal.log: Claude Code in a pty, as mtv's terminal replays it."""
    wd = f'{shown}/{name}/loop'
    B, D, G, M, R = '\x1b[1m', '\x1b[2m', '\x1b[32m', '\x1b[35m', '\x1b[0m'
    box = 60
    lines = [
        f'{M}╭{"─" * box}╮{R}',
        f'{M}│{R} {M}✻{R} {B}Welcome to Claude Code!{R}{" " * (box - 26)}{M}│{R}',
        f'{M}│{R}{" " * box}{M}│{R}',
        f'{M}│{R}   {D}cwd: {wd[:box - 9]}{R}{" " * max(0, box - 8 - len(wd[:box - 9]))}{M}│{R}',
        f'{M}╰{"─" * box}╯{R}',
        '',
        f"{D}>{R} You are the operator's agent in the 10km operator session {name}, in its loop "
        f'worktree {wd}. Read prompts/session.md there and follow it.',
        '',
        f'{G}●{R} {B}Read{R}(prompts/session.md)',
        f'  {D}⎿  Read 64 lines{R}',
        f'{G}●{R} {B}Bash{R}(msm session get {name})',
        f'  {D}⎿  {{"name": "{name}", "role": "operator", "status": "active", ...}}{R}',
        f'{G}●{R} {B}Bash{R}(msm issue list \'{{"status": "open", "assignee_role": "operator"}}\')',
        f'  {D}⎿  {len(esc)} issues{R}',
        '',
        f'{G}●{R} Session {name} is ready. The loop is {state}, and {len(esc)} escalations wait for you:',
    ]
    for e in esc:
        lines.append(f'  - {e["title"]} ({e["severity"]})')
    lines += ['', '  What would you like to do?', '', f'{D}>{R} {DEMO_TYPED}', '',
              f'{M}✻{R} Reading {DEMO_ESCALATION.rstrip(":")}… {D}(esc to interrupt){R}', '']
    return '\r\n'.join(lines).encode()


def add_demo_session(api, at, root, shown):
    """DEMO ADDITION (see above): add the session to the snapshot. None when added, else why not:
    the loop has no open operator escalation titled DEMO_ESCALATION, already has a session of
    that name, or leaves no room for it before the stop."""
    live, n = api['live'], DEMO_SESSION
    esc = [e for e in live['escalations'] if e.get('assignee_role') == 'operator' and e.get('status') == 'open']
    target = [e for e in esc if (e.get('title') or '').startswith(DEMO_ESCALATION)]
    if not target:
        return f'no open operator escalation {DEMO_ESCALATION}...'
    if n in api['session']:
        return f'the loop already has a session {n}'
    # It starts after everything it would have seen had happened (the loop's last change, the
    # escalations it lists, the repos' last commits before the stop), so its terminal, clean
    # worktrees (behind 0) and the loop's state are as they were then.
    seen = [epoch(live['loop'].get('updated_at'))] + [epoch(e.get('created_at')) for e in esc]
    seen += [r.get('when') for r in live.get('repos') or [] if isinstance(r.get('when'), (int, float)) and r['when'] < at]
    start = int(max([s for s in seen if s] or [at])) + DEMO_AFTER
    if start > int(at) - 4 * 60:
        return 'no room before the stop'   # it couldn't have read and typed yet
    lp = live['loop']
    state = ('stopped' + (f" ({lp['reason']})" if lp.get('reason') else '')) if lp.get('stopped') else 'running'
    pids = [int(m.group(1)) for s in live['sessions'] if (m := re.match(r'process:(\d+):', s.get('handle') or ''))]
    pid = max(pids or [70000]) + 587    # a later process than the sessions before it
    handle = f'process:{pid}:{time.strftime("%a %b %d %H:%M:%S %Y", time.gmtime(start + 1))}'
    row = {'name': n, 'role': 'operator', 'cycle': None, 'status': 'active', 'handle': handle,
           'working_directory': f'{shown}/{n}', 'kind': 'interactive', 'started_at': iso(start),
           'ended_at': None, 'closed': False, 'cost_usd': None, 'credits': None, 'alive': True}
    live['sessions'].append(dict(row))
    live['sessions'].sort(key=lambda s: s.get('started_at') or '')
    live['counts']['sessions'] += 1
    srch = api['sessions']
    srch['rows'].append(dict(row, usage={'runs': 0, 'duration_ms': None, 'num_turns': None,
                                         'input_tokens': None, 'output_tokens': None}))
    srch['rows'].sort(key=lambda s: s['name'])                            # as sessions.search: started_at
    srch['rows'].sort(key=lambda s: s.get('started_at') or '', reverse=True)   # descending, then name
    srch['total'] += 1
    api['session'][n] = {'session': dict(row), 'usage': [], 'task': None, 'name': n,
                         'kind': 'interactive', 'exit_code': None, 'cancelled': False,
                         'commits': []}           # an operator session's Loop-Session commits: none yet
    def sha(repo, short):               # full, as sessions.worktrees gives them
        p = subprocess.run(['git', '-C', os.path.join(root, 'central', repo), 'rev-parse', '--verify', '-q',
                            f'{short}^{{commit}}'], capture_output=True, text=True)
        return p.stdout.strip() or short if p.returncode == 0 else short
    repos = [{'repo': r['name'], 'path': f'{shown}/{n}/{r["name"]}', 'branch': n, 'head': sha(r['name'], r['commit']),
              'curated_branch': r['branch'], 'curated_commit': sha(r['name'], r['commit']), 'commits': [], 'ahead': 0,
              'commits_truncated': False, 'behind': 0, 'files': [], 'files_total': 0, 'files_truncated': False,
              'diffstat': {'files': 0, 'insertions': 0, 'deletions': 0, 'truncated': False, 'rows': []}}
             for r in live.get('repos') or []]
    op = {'name': n, 'user': DEMO_USER, 'role': 'operator', 'kind': 'interactive', 'state': 'running',
          'label': 'running', 'exit_code': None, 'alive': True, 'status': 'active', 'closed': False,
          'started_at': iso(start), 'ended_at': None, 'commits': [], 'cancelled': False, 'cancelled_at': None,
          'branches': [], 'escalations': [],
          'worktrees': {'name': n, 'working_directory': f'{shown}/{n}', 'repos': repos}, 'worktrees_error': None}
    api['opsession'][n] = op
    api['opsessions']['sessions'].append({k: op[k] for k in ('name', 'user', 'kind', 'state', 'label', 'exit_code',
                                                             'status', 'started_at', 'ended_at')}
                                         | {'ahead': 0, 'uncommitted': 0, 'worktrees_error': None})
    tl = api['timeline']
    tl['rows'].append({'n': n, 'role': 'operator', 'cycle': None, 's': float(start), 'e': float(at),
                       'active': True, 'harness': None})
    tl['rows'].sort(key=lambda r: r['s'])
    if tl['total'] > len(tl['rows']) - 1:          # a timeline cut to its latest spans stays that long
        tl['rows'] = tl['rows'][1:]
    tl['total'] += 1
    st = (api['status'].get('status') or {}).get('sessions')
    if isinstance(st, dict):
        st.setdefault('active', []).append({'name': n, 'role': 'operator', 'cycle': None, 'started_at': iso(start),
                                            'running_secs': int(at) - start, 'timeout_secs': None,
                                            'handle': handle, 'pid': pid})
    # Its text comes from loop data (escalation titles): scrubbed and checked like the rest.
    # The escalations to the operator open when it started: those open at the stop, and any answered
    # or resolved between its start and the stop; most severe first, then newest.
    then = [i for i in api['issues']['rows'] if i.get('type') == 'escalation' and i.get('assignee_role') == 'operator'
            and (epoch(i.get('created_at')) or 0) <= start
            and not any((epoch(i.get(k)) or at + 1) <= start for k in ('answered_at', 'resolved_at'))]
    sev = {'blocking': 0, 'high': 1, 'low': 2}
    then.sort(key=lambda i: i.get('created_at') or '', reverse=True)
    then.sort(key=lambda i: sev.get(i.get('severity'), 3))
    text = scrub(demo_terminal(n, shown, then, state).decode(), root, shown)
    api['terminal'] = {n: {'data': base64.b64encode(text.encode()).decode('ascii'), 'alive': True, 'code': None},
                       '_text': text}
    api['demo_session'] = n             # the banner says it was added
    return None


def scrub(text, root, shown):
    """Hide local paths: the loop root becomes `shown`, the home directory ~."""
    home = os.path.expanduser('~')
    for p, r in ((os.path.realpath(root), shown), (root, shown), (os.path.realpath(home), '~'), (home, '~')):
        text = text.replace(json.dumps(p)[1:-1], r)
    return text


def check(text):
    """Warn about anything that looks like a secret or a local path."""
    pats = {
        'AWS key': r'AKIA[0-9A-Z]{16}', 'GitHub token': r'gh[pousr]_[A-Za-z0-9]{20,}', 'API key': r'\bsk-[A-Za-z0-9_-]{20,}',
        'bearer token': r'Bearer\s+[A-Za-z0-9._-]{20,}', 'assignment': r'(?i)(?:password|secret|token|api[_-]?key)["\']?\s*[=:]\s*["\']?[A-Za-z0-9/+_-]{12,}',
        'home path': r'/(?:Users|home)/[A-Za-z0-9._-]+',
    }
    found = {k: sorted(set(re.findall(p, text)))[:5] for k, p in pats.items()}
    return {k: v for k, v in found.items() if v}


SHIM = r"""<script src="snapshot.js"></script>
<script>
/* Demo: answers mtv's API from window.__MTV_SNAPSHOT. Read-only. */
(()=>{const real=window.fetch.bind(window);
 const J=(o,st)=>new Response(JSON.stringify(o),{status:st||200,headers:{'Content-Type':'application/json',ETag:'"snap"'}});
 const NF=()=>J({error:'not found'},404),OFF=()=>J({error:'Not in the demo: a read-only snapshot.'},404);
 const page=(R,q,x)=>{const off=+q.get('offset')||0,lim=Math.min(500,+q.get('limit')||50);return Object.assign({total:R.length,offset:off,rows:R.slice(off,off+lim)},x||{})};
 const has=(s,v)=>(v||'').toLowerCase().includes(s),own=(o,k)=>k!=null&&Object.prototype.hasOwnProperty.call(o,k)?o[k]:null;
 const sum=(R,k,d)=>{const v=R.map(r=>r[k]).filter(x=>x!=null);return v.length?Math.round(v.reduce((a,b)=>a+b,0)*10**d)/10**d:null};
 window.fetch=async(u,o)=>{const url=new URL(u,location.href);if(!url.pathname.includes('/api/'))return real(u,o);const S=window.__MTV_SNAPSHOT;
  if(!S)return J({error:'Demo snapshot (snapshot.js) not loaded.'},500);
  const parts=url.pathname.split('/api/').pop().split('/'),q=url.searchParams;
  if(o&&o.method==='POST')return J({error:'This is a read-only demo: actions are off.'},403);
  if(parts[0]==='loops')return J(S.loops);
  const k=parts[1],id=q.get('id'),s=(q.get('q')||'').toLowerCase();
  if(k==='live'){const h=o&&o.headers;if(h&&(h['If-None-Match']||(h.get&&h.get('If-None-Match')))==='"snap"')return new Response(null,{status:304,headers:{ETag:'"snap"'}});return J(S.live)}
  if(k==='metrics')return J(S.metrics[q.get('by')]||S.metrics.cycle);
  if(k==='timeline'){const fr=+q.get('from')||0,to=+q.get('to')||1e12,t=Object.assign({},S.timeline);t.rows=S.timeline.rows.filter(r=>r.e>=fr&&r.s<=to);t.total=t.rows.length;t.from=fr;if(q.get('to'))t.to=to;return J(t)}
  if(k==='cycles')return J(page(S.cycles.rows.filter(c=>!s||has(s,c.headline)||has(s,(S.cycle[c.id]||{}).report)),q));
  if(k==='issues'){const ok=(f,v)=>!q.get(f)||q.get(f)==='all'||v===q.get(f);
   return J(page(S.issues.rows.filter(i=>ok('type',i.type)&&ok('status',i.status)&&ok('severity',i.severity)&&ok('assignee_role',i.assignee_role)&&ok('assigner_role',i.assigner_role)&&(!s||has(s,i.title)||has(s,(S.issue[i.id]||{}).description)||has(s,(S.issue[i.id]||{}).resolution))),q))}
  if(k==='sessions'){const ok=(f,v)=>!q.get(f)||q.get(f)==='all'||v===q.get(f),cl=q.get('closed'),cy=q.get('cycle');
   const R=S.sessions.rows.filter(r=>ok('role',r.role)&&ok('status',r.status)&&(cl!=='true'&&cl!=='false'||r.closed===(cl==='true'))&&(cy==null||cy===''||r.cycle===+cy)&&(!s||has(s,r.name)));
   return J(page(R,q,{totals:{cost_usd:sum(R,'cost_usd',4),credits:sum(R,'credits',2)}}))}
  if(k==='docs'||k==='status'||k==='opsessions'||k==='schedules')return J(S[k]);
  /* Gate failures: what the loop's evidence had (the page asks only when it has some); the host monitor
     would be the building machine's, not the loop's, so the demo has none. */
  if(k==='gates'){const G=S.gates;if(!G)return J({rows:[],unsupported:'Not in the demo: the snapshot has no gate runs.'});const cy=q.get('cycle'),n=q.get('session');
   if(cy!=null)return J(own(G.cycle,cy)||{rows:[]});if(n!=null)return J(own(G.session,n)||{rows:[]});
   const w=Math.min(200,Math.max(1,+q.get('pages')||1)*20),R=G.all.rows||[];return J({rows:R.slice(0,w),more:R.length>w})}
  if(k==='host')return J({unsupported:'Not in the demo: a read-only snapshot.'});
  if(k==='cycle'||k==='task'||k==='issue'){const r=own(S[k],id);return r?J(r):NF()}
  if(k==='session'||k==='opsession'){const r=own(S[k],q.get('name'));return r?J(r):NF()}
  if(k==='log')return J(own(S.log,q.get('session'))||{exists:false,events:[]});
  /* A recorded terminal.log (the demo operator session's), read as sessions.terminal_read reads it;
     any other terminal is empty, its agent gone, so the page shows it without an error. */
  if(k==='terminal'){const T=own(S.terminal||{},q.get('name'));if(!T)return J({data:'',offset:+q.get('offset')||0,start:0,alive:false,code:null});
   const all=atob(T.data),off=q.get('replay')?0:Math.max(0,+q.get('offset')||0),n=q.get('replay')?262144:Math.min(1048576,Math.max(1,+q.get('max_bytes')||65536)),d=all.slice(off,off+n);
   return J({data:btoa(d),offset:off+d.length,start:0,alive:T.alive,code:T.code})}
  if(k==='worktrees')return OFF();
  return NF()}})();
</script>
"""

CLOCK = """<script>/* Demo: the clock stands still at the moment the loop stopped, so ages, durations and the timeline read as they did then. */
(()=>{const S=window.__MTV_SNAPSHOT;if(!S)return;const T=S.snapshot_at*1000,R=Date;
 const F=function(...a){return a.length?new R(...a):new R(T)};F.now=()=>T;
 /* ECharts times its animations with the clock, so with the clock stopped the charts never grow: draw them without animation. */
 if(window.echarts){const init=echarts.init;echarts.init=function(...a){const c=init.apply(this,a),so=c.setOption;c.setOption=function(o,...r){return so.call(this,o&&typeof o==='object'?Object.assign({},o,{animation:false}):o,...r)};return c}}F.UTC=R.UTC;F.parse=R.parse;F.prototype=R.prototype;window.Date=F})();</script>
"""

BANNER = """<div id="demo-banner"><span>mtv demo · a read-only snapshot of the <b id="snapn"></b> loop, taken <span id="snapt"></span><span id="snapd" hidden>, with one operator session added to show the terminal</span> · <a href="https://github.com/pingdynasty/mtv" target="_blank" rel="noopener">mtv on GitHub</a></span><a id="demo-close" href="../" title="Close the demo and return to tenkm.org" aria-label="Close the demo and return to tenkm.org"><svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 3l10 10M13 3L3 13" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg><span>Close</span></a></div>
<style>#demo-banner{position:sticky;top:0;z-index:50;display:flex;align-items:center;justify-content:center;min-height:32px;font:13px var(--page-sans);background:var(--page-lime);color:var(--page-on,#fff);padding:6px 104px 6px 14px;text-align:center}#demo-banner a{color:inherit;text-decoration:underline}#demo-banner b{font-weight:600}#demo-close{position:absolute;right:8px;top:50%;transform:translateY(-50%);display:inline-flex;align-items:center;gap:6px;padding:3px 10px;border:1px solid currentColor;border-radius:4px;font-weight:600;text-decoration:none!important;white-space:nowrap}#demo-close:hover,#demo-close:focus-visible{background:rgba(255,255,255,.2)}@media(max-width:600px){#demo-banner{padding-right:48px}#demo-close span{display:none}#demo-close{padding:5px 7px}}</style>
<script>addEventListener("keydown",e=>{if(e.key==="Escape"&&!document.querySelector("dialog[open],.modal:not([hidden])")&&!/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName))location.href="../"})</script>
<script>(()=>{const S=window.__MTV_SNAPSHOT;if(!S)return;document.getElementById('snapn').textContent=S.live.name;document.getElementById('snapd').hidden=!S.demo_session;
 document.getElementById('snapt').textContent=new Date(S.snapshot_at*1000).toLocaleString([],{day:'numeric',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit',hourCycle:'h23'})})()</script>
"""


def page(static):
    with open(os.path.join(static, 'index.html'), encoding='utf-8') as f:
        h = f.read()
    tag = '<script src="/static/vendor/echarts.min.js"></script>'
    if tag not in h or '<body>' not in h or '<title>' not in h:
        sys.exit("build: mtv's index.html doesn't have the expected script tag, <title> or <body>; update build.py")
    # snapshot.js (in SHIM) must load before CLOCK, which reads the snapshot time.
    h = h.replace(tag, '<script src="vendor/echarts.min.js"></script>\n' + SHIM + CLOCK, 1)
    # The icon inline: the page draws it on a canvas to badge it, and from disk (file://) a
    # canvas with a file's image on it can't be read back. Its other files (xterm.js) beside it.
    icon = os.path.join(static, 'favicon.svg')
    if os.path.exists(icon):
        with open(icon, 'rb') as f:
            h = h.replace('/static/favicon.svg', 'data:image/svg+xml;base64,' + base64.b64encode(f.read()).decode())
    h = h.replace("'/static/", "'").replace('"/static/', '"')
    if '/static/' in h:
        sys.exit("build: mtv's index.html names /static/ in a way build.py doesn't rewrite; update build.py")
    h = re.sub(r'<title>[^<]*</title>', '<title>mtv demo · tenkm.org</title>\n<meta name="description" content="A read-only snapshot of a 10km agent loop in mtv, the monkey televisor.">', h, count=1)
    # The site's icon instead of mtv's, unbadged: the badge would swap it for mtv's.
    h = re.sub(r'<link rel="icon"[^>]*>', '', h)
    h = h.replace('</title>', '</title>\n' + ICONS, 1)
    if 'function setIcon(href,type){' not in h:
        sys.exit("build: mtv's index.html has no setIcon(); update build.py")
    h = h.replace('function setIcon(href,type){', 'function setIcon(href,type){return;', 1)
    h = h.replace('<body>', '<body>' + BANNER, 1)
    return h


# The site's favicon, from the site root (the demo lives one level down).
ICONS = ('<link rel="icon" id="favicon" href="../favicon.svg" type="image/svg+xml">\n'
         '<link rel="icon" href="../favicon.ico" sizes="any">\n'
         '<link rel="apple-touch-icon" href="../apple-touch-icon.png">'
         '\n<link rel="manifest" href="../site.webmanifest">')


def main(argv=None):
    ap = argparse.ArgumentParser(description='Build the tenkm.org demo from a 10km loop.')
    ap.add_argument('root', metavar='LOOP_ROOT')
    ap.add_argument('--mtv', help='mtv 0.6 checkout (default: installed mtv)')
    ap.add_argument('--tenkm', help="10km checkout serving the loop (default: the loop's central/loop)")
    ap.add_argument('--out', default=HERE, help='site folder (default: this folder)')
    ap.add_argument('--name', help='loop name shown in the demo')
    ap.add_argument('--root-as', help='the loop root as the demo shows it (default: ~/... or its folder name)')
    ap.add_argument('--at', help='freeze the demo clock at this UTC time, e.g. 2026-11-20T09:24:37Z (default: the loop\'s last activity)')
    ap.add_argument('--no-demo-session', action='store_true',
                    help='leave out the demo operator session build.py adds (see DEMO ADDITION)')
    ap.add_argument('--force', action='store_true', help='write even if the secrets check finds something')
    ns = ap.parse_args(argv)
    root = os.path.abspath(os.path.expanduser(ns.root))
    if not os.path.exists(os.path.join(root, '.10km', 'loop.db')):
        sys.exit(f'build: no loop database at {root}/.10km/loop.db')
    tenkm = os.path.abspath(os.path.expanduser(ns.tenkm)) if ns.tenkm else None
    exe = os.path.join(tenkm or os.path.join(root, 'central', 'loop'), 'bin', '10km')
    if not os.path.exists(exe):
        sys.exit(f'build: no 10km at {exe}')
    at = epoch(ns.at) if ns.at else None
    if ns.at and at is None:
        sys.exit(f'build: --at {ns.at!r} is not a UTC time like 2026-11-20T09:24:37Z')
    name = ns.name or os.path.basename(root)
    home = os.path.expanduser('~')
    shown = ns.root_as or ('~/' + os.path.relpath(root, home) if root.startswith(home + os.sep) else os.path.basename(root))
    mtv, static = load_mtv(ns.mtv)
    html = page(static)                         # before anything is written: it may refuse
    at = at or stopped_at(root)
    tmp = tempfile.mkdtemp(prefix='tenkm-demo-')
    try:
        api = snapshot(mtv, root, tenkm, name, at, tmp)
        api['terminal'] = {}
        if not ns.no_demo_session:
            why = add_demo_session(api, at, root, shown)
            if why is None:
                print(f'build: added the demo operator session {DEMO_SESSION} (not loop data; --no-demo-session to leave it out)')
            else:
                print(f'build: no demo operator session: {why}')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    term = api['terminal'].pop('_text', '')     # the demo session's terminal, checked as text
    text = scrub(json.dumps(api, default=str, separators=(',', ':')), root, shown)
    found = check(text + '\n' + term)
    if found:
        print('build: the snapshot contains things that look private:')
        for k, v in found.items():
            print(f'  {k}: {", ".join(v)}')
        if not ns.force:
            sys.exit('build: nothing written; fix the loop data or pass --force')
    demo = os.path.join(os.path.abspath(ns.out), 'demo')
    os.makedirs(os.path.join(demo, 'vendor'), exist_ok=True)
    with open(os.path.join(demo, 'snapshot.js'), 'w', encoding='utf-8') as f:
        f.write('window.__MTV_SNAPSHOT=' + text.replace('</', '<\\/') + ';\n')
    with open(os.path.join(demo, 'index.html'), 'w', encoding='utf-8') as f:
        f.write(html)
    for fn in os.listdir(os.path.join(static, 'vendor')):
        shutil.copyfile(os.path.join(static, 'vendor', fn), os.path.join(demo, 'vendor', fn))
    old = os.path.join(demo, 'snapshot.json')
    if os.path.exists(old):
        os.remove(old)
    c = api['live']['counts']
    tk = api['live'].get('tenkm') or {}
    print(f'build: {name}: {c["cycles"]} cycles, {c["tasks"]} tasks, {c["issues"]} issues, '
          f'{c["sessions"]} sessions ({c["usage_sessions"]} with usage); clock frozen at {iso(api["snapshot_at"])}; {len(text) / 1e6:.1f} MB; '
          f'mtv {mtv.__version__}, 10km {tk.get("version")}')
    print(f'build: wrote {demo}/ (open demo/index.html, or serve {os.path.abspath(ns.out)})')


if __name__ == '__main__':
    main()
