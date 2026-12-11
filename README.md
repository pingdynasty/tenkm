# tenkm.org

Static site: a landing page and an mtv demo on a read-only snapshot of the bruckert-10km loop.

    index.html            landing page
    favicon.svg, favicon.ico, apple-touch-icon.png   site icon (Source Serif 4 "10")
    site.webmanifest, icon-192.png, icon-512.png     home-screen icons
    demo/index.html       mtv's page, with a shim that answers its API from snapshot.js
    demo/snapshot.js      precomputed API responses (a script, so the demo also opens from disk)
    demo/vendor/          Apache ECharts (Apache-2.0), xterm.js and its fit addon (MIT)
    build.py              writes demo/ from a loop
    tools/                the scripts that ported the bruckert-10km copy to 10km 0.4 and later (below)

`build.py` writes `demo/` from a loop. It needs mtv 0.6, installed or as `--mtv`, and a 10km
with `10km mcp` and `status.get` (10km 0.2 or later): the loop's own `central/loop`, or a 10km
checkout as `--tenkm`, which serves the loop with `LOOP_ROOT` set. It runs mtv's own server code
on that `10km mcp --read-only` and records every API answer the page can ask for, with the clock
stopped at the loop's last activity (`--at` to choose). mtv's page gets a frozen `Date`; 10km,
which has no clock setting, gets a `sitecustomize.py` on `PYTHONPATH` that stops `time.time()`
and `datetime.now()`.

    python3 build.py ~/loops/alpha --mtv ~/devel/mtv

`--root-as PATH` shows the loop root as PATH (by default `~/...`), and `--name` names the loop.
It refuses to write anything that looks like a secret or a local path, unless `--force`.

The demo is read-only: every action mtv offers (the loop's buttons, answers, issue changes,
schedules, the budget, sessions and terminals) is off, with the demo as the reason. mtv's host
monitor would show the building machine, not the loop, so the demo leaves it out; its gate
failures show only when the loop's evidence has failed gate runs (the bruckert-10km copy has none).

**The demo session.** The demo adds one thing the loop never had: an interactive operator
session, `operator-alice-7q2mfk4d`, so the page can show its terminal. It starts a minute after
the last change it would have seen (here five minutes before the stop; none if that leaves under
four minutes), and its terminal shows operator `alice` typing an answer to an open escalation
(the one titled `ESC11: ...`) that its agent hasn't acted on yet, so the escalation stays open.
`build.py` makes all of its records (marked `DEMO ADDITION` there), and the banner says it was
added. `--no-demo-session` leaves it out.

**The bruckert-10km demo** is a copy of that loop as it stopped on 2026-11-23, ported to 10km
0.6.0 and built with mtv 0.6.0:

1. The copy: loop.db as it was at the stop (schema 2); each central repo cloned and kept on its
   curated branch at its commit at the stop (`loop` at e075cd2 on `bruckert`, the others on
   `bruckert-patching`); `.10km/actions.log` and `.10km/usage.jsonl` cut to the lines at or before
   the stop; and a `.10km/config.json` holding the settings of the loop's `config.env` then.
2. Schema 2 to 3, which 10km never shipped: `tools/migrate_v2_v3.py`. It renames the sessions'
   `created_at` and `updated_at` to `started_at` and `ended_at` (null while active) and adds
   `kind`, `closed`, `cost_usd`, `credits` and `agent_log`; `--verify` checks the result against
   10km 0.3.0's `tenkm/msm.py`.
3. Schema 3 to 4: 10km 0.4.0's `10km init`, from a separate 10km checkout at v0.4.0 with
   `LOOP_ROOT` set to the copy. It numbers the issues (titles keep their `ESCn`) and records each
   repo's curated branch. It also appends an `issue migrate` line per issue to the action log,
   dated when it runs: the backfill's `--until` leaves them out, and nothing the demo shows reads them.
4. The sessions the old 10km deleted: `tools/backfill_sessions.py` adds them back, closed, from the
   action log (role, cycle, times, done, expired or cancelled) and usage.jsonl (cost).
5. `tools/demo_fixups.py`: `--rename-user OLD=NEW` renames the operator's sessions,
   `operator-OLD-*` to `operator-NEW-*` (suffixes kept), in loop.db and the logs, and mtv's
   "(by OLD via mtv)" signature with them; the operator passes the names when building, and they
   stay out of this repo. It also writes
   `.10km/dispatch.json`, the dispatcher's record of its last pass, which the copy lost, as a
   pass at the stop, ok (as the earlier demo showed it).
6. Schema 4 to 5: 10km 0.6.0's `10km init`, from a 10km checkout at v0.6.0, with the clock
   stopped at the stop (build.py's `FREEZE` as `sitecustomize.py` in a folder CLOCK, and
   `TENKM_DEMO_NOW`, the stop in epoch seconds), so the `auditor` schedule it makes from the
   Auditor sessions is created then. Schedules replace audits: it drops the five audit reports (its
   backup keeps them; mtv 0.6 has no audit pages), and gives each Auditor session the cycle planned
   last before it started. It adds nothing to the action log.

        python3 tools/migrate_v2_v3.py COPY/.10km/loop.db --verify msm-0.3.0.py
        LOOP_ROOT=COPY 10km-0.4.0/bin/10km init
        python3 tools/backfill_sessions.py COPY --root-as ~/devel/bruckert-10km --until 2026-11-23T15:30:52Z
        python3 tools/demo_fixups.py COPY --at 2026-11-23T15:30:52Z --rename-user OLD=NEW
        PYTHONPATH=CLOCK TENKM_DEMO_NOW=1795447852 LOOP_ROOT=COPY 10km-0.6.0/bin/10km init
        python3 build.py COPY --mtv mtv-0.6.0 --tenkm 10km-0.6.0 --name bruckert-10km \
            --root-as '~/devel/bruckert-10km' --at 2026-11-23T15:30:52Z

Serve the folder as-is (GitHub Pages, Netlify, S3, any static host). No server code.
To preview: `python3 -m http.server -d . 8000` and open http://127.0.0.1:8000/.
