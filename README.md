# tenkm.org

Static site: a landing page and an mtv demo on a read-only snapshot of the bruckert-10km loop.

    index.html            landing page
    demo/index.html       mtv's page, with a shim that answers its API from snapshot.json
    demo/snapshot.js      precomputed API responses (a script, so the demo also opens from disk)
    demo/vendor/          Apache ECharts (Apache-2.0)

`build.py` writes `demo/` from a loop; it needs mtv 0.1.x (`--mtv` pointing at a 0.1 checkout),
whose `mtv.data` layer later releases replaced with MCP.

Serve the folder as-is (GitHub Pages, Netlify, S3, any static host). No server code.
To preview: `python3 -m http.server -d . 8000` and open http://127.0.0.1:8000/.
