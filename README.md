# tenkm.org

Static site: a landing page and an mtv demo on a read-only snapshot of the bruckert-10km loop.

    index.html            landing page
    favicon.svg, favicon.ico, apple-touch-icon.png   site icon (Source Serif 4 "10")
    site.webmanifest, icon-192.png, icon-512.png     home-screen icons
    demo/index.html       mtv's page, with a shim that answers its API from snapshot.js
    demo/snapshot.js      precomputed API responses (a script, so the demo also opens from disk)
    demo/vendor/          Apache ECharts (Apache-2.0), xterm.js and its fit addon (MIT)

`build.py` writes `demo/` from a loop. It needs mtv 0.2, installed or as `--mtv`, and a
loop on a 10km with `10km mcp` and `status.get` (10km 0.2 or later): it runs mtv's own
server code on the loop's `10km mcp --read-only` and records every API answer the page
can ask for, with the clock stopped at the loop's last activity (`--at` to choose).
mtv's page gets a frozen `Date`; 10km, which has no clock setting, gets a
`sitecustomize.py` on `PYTHONPATH` that stops `time.time()` and `datetime.now()`.

    python3 build.py ~/loops/alpha --mtv ~/devel/mtv

A loop on an older 10km needs porting first, on a copy: merge 10km's release into the
copy's `central/loop`, and bring its database to the schema that 10km reads (10km has
no migration). The bruckert-10km demo is a copy of the stopped loop ported to 10km 0.2.2:
its database went from schema 2 to 3, which renames the sessions' `created_at` and
`updated_at` to `started_at` and `ended_at` (null while active) and adds `kind`, `closed`,
`cost_usd`, `credits` and `agent_log`. It was built with `--root-as ~/devel/bruckert-10km`.

Serve the folder as-is (GitHub Pages, Netlify, S3, any static host). No server code.
To preview: `python3 -m http.server -d . 8000` and open http://127.0.0.1:8000/.
