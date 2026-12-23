"""Build one web page that explains R.E.A.C.T. in plain English, with two real simulated flights to watch.

    python examples/plain_english_demo.py --out runs/plain-demo

Then open ``runs/plain-demo/index.html``. Free and offline: no API key, no model, no network. The two flights are
flown by fixed rules written by a person, and the practice experiment uses a scripted stand-in, so the page shows how
the project works and reports no result about any AI. The output folder must be new.
"""
from __future__ import annotations

import argparse
import html
import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

from rewardbench.environments import make_environment
from rewardbench.environments.apollolander import constant_controller, demonstration_guidance_controller
from rewardbench.environments.apollolander.flight_record import ORIGIN_HAND_SPECIFIED

ROOT = Path(__file__).resolve().parents[1]
GAME = ROOT / "frontend" / "apollolander"
# The same physics, drawing and replay code as experiment/replay.html, copied into the page so it opens without a server.
SCRIPTS = ("upstream/perlin.js", "experiment/physics.js", "experiment/render.js", "experiment/replay.js")
START = 0            # a development start; reserved and held-out starts are never used here
MAX_STEPS = 8000
FLIGHTS = (("Engine off", "The ship only falls. Nobody touches the controls.", lambda: constant_controller(0.0, 0)),
           ("A person's rule", "A fixed rule that a person wrote steers the ship.", demonstration_guidance_controller))
ARMS = (("Shown its scores and flight details", "numerical"), ("Shown neither", "nofeedback"))
ENDINGS = {"landed": "a gentle landing", "hard_landing": "a hard landing", "crashed": "a crash",
           "landed_outside_zone": "a landing away from the pad", "timeout": "time running out"}   # physics.js statuses


def fly() -> list[dict[str, Any]]:
    """Two flights from the same start, each re-run and checked against its own record before it is shown."""
    adapter = make_environment("ApolloLander", research_mode=True, max_steps=MAX_STEPS)
    flights = []
    for title, text, controller in FLIGHTS:
        result = adapter.evaluate(controller(), [START], revision=1, max_steps=MAX_STEPS, split="development",
                                  origin=ORIGIN_HAND_SPECIFIED)
        record = result["episodes"][0]["flight_record"]
        if adapter.verify_flight_record(record)["matched"] is not True:
            raise RuntimeError(f"flight {title!r} did not replay to the same ending")
        flights.append({"title": title, "text": text, "record": record})
    return flights


def practise(out: Path) -> list[dict[str, Any]]:
    """Run both versions of the practice experiment with the scripted stand-in; report only whether it changed its settings."""
    rows = []
    for label, arm in ARMS:
        database = out / f"{arm}.sqlite"
        command = [sys.executable, "-m", "rewardbench.run", "--mode", "mock", "--database", str(database),
                   "--config", str(ROOT / f"configs/apollolander_offline_development_{arm}.yaml")]
        done = subprocess.run(command, cwd=ROOT, text=True, capture_output=True)
        if done.returncode != 0:
            raise RuntimeError(f"practice run failed ({arm}):\n{done.stdout}{done.stderr}")
        connection = sqlite3.connect(database)
        try:
            tries = connection.execute("SELECT provider, parameters_json FROM attempts ORDER BY revision_index").fetchall()
        finally:
            connection.close()
        if not tries or {provider for provider, _ in tries} != {"mock"}:
            raise RuntimeError("the practice run must use only the scripted stand-in")
        rows.append({"label": label, "tries": len(tries), "changed": len({settings for _, settings in tries}) > 1})
    return rows


def page(flights: list[dict[str, Any]], practice: list[dict[str, Any]]) -> str:
    cards = "".join(
        f'<figure><canvas width="1920" height="1080" data-flight="{i}" role="img" aria-label="{html.escape(f["title"])}: '
        f'simulated flight"></canvas><figcaption><b>{html.escape(f["title"])}.</b> {html.escape(f["text"])} This flight '
        f'ends in {ENDINGS[f["record"]["terminal"]["status"]]}. '
        f'<span class="check" data-check="{i}"></span></figcaption></figure>' for i, f in enumerate(flights))
    rows = "".join(f"<tr><td>{html.escape(r['label'])}</td><td>{r['tries']}</td><td>{'yes' if r['changed'] else 'no'}</td></tr>"
                   for r in practice)
    data = json.dumps([f["record"] for f in flights]).replace("<", "\\u003c")
    code = "\n".join((GAME / name).read_text(encoding="utf-8") for name in SCRIPTS)
    license_text = html.escape((GAME / "upstream" / "LICENSE").read_text(encoding="utf-8"))
    return (TEMPLATE.replace("@@CARDS@@", cards).replace("@@ROWS@@", rows).replace("@@LICENSE@@", license_text)
            .replace("@@DATA@@", data).replace("@@CODE@@", code))


TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>R.E.A.C.T. in plain English</title>
<style>
  body { margin: 0; background: #0b0d17; color: #e9eefc; font: 17px/1.6 system-ui, sans-serif; }
  main { max-width: 880px; margin: 0 auto; padding: 32px 20px 64px; }
  h1 { line-height: 1.2; } h2 { margin-top: 2em; }
  .note { border: 1px solid #d6de7a; border-radius: 6px; padding: 12px 16px; }
  .flights { display: grid; gap: 20px; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); }
  figure { margin: 0; } canvas { width: 100%; border: 1px solid #36405f; border-radius: 6px; display: block; }
  figcaption { font-size: 15px; margin-top: 8px; } .check { color: #d6de7a; }
  button { font: inherit; padding: 8px 18px; margin: 12px 0; }
  table { border-collapse: collapse; } td, th { border: 1px solid #36405f; padding: 6px 12px; text-align: left; }
  pre { white-space: pre-wrap; font-size: 13px; }
</style>
</head>
<body><main>
<h1>Can an AI learn to land a rocket just by trying?</h1>
<p>R.E.A.C.T. is a fair test for that question. An AI tries to land a small moon rocket in a simple game, sees what
happened, and tries again. We measure whether it really gets better.</p>
<p class="note"><b>There is no AI on this page.</b> The flights are flown by fixed rules that a person wrote, and the
practice run uses a scripted stand-in. This page shows how the test works. It is not a result.</p>

<h2>Watch two flights</h2>
<p>Both start in the same place. The yellow line is the landing pad, and the circle marks the
ship. The flights are speeded up.</p>
<button id="again" type="button">Play again</button>
<div class="flights">@@CARDS@@</div>
<p>The simulator decides how each flight ended. A player saying "I landed" never counts. Every flight is saved move by
move, so anyone can run it again and check that it ends the same way. Your browser just did that for these two.</p>

<h2>What makes the test fair</h2>
<p>If a player improves, was it because of what it was told about its flights, or would it
have improved anyway? To find out, the same
experiment runs twice. One player is shown its scores and details of how
each flight ended. The other is shown neither. Everything else is the same.</p>
<p>We just ran both versions on your computer with the scripted stand-in:</p>
<table><tr><th>Version</th><th>Tries</th><th>Changed its settings?</th></tr>@@ROWS@@</table>
<p>The stand-in is <b>written</b> to change only when it is shown a score. So this only confirms that scores reach one
player and stay hidden from the other. It says nothing about how an AI would behave.</p>

<h2>What is still unknown</h2>
<p>The main goal is an AI that plays the original game using only pictures of the screen and a keyboard. No AI has
played that version yet, so there is no answer yet. For what was tried before and what it did and did not show, read
<code>docs/EXPLAINED.md</code>.</p>

<h2>Credits</h2>
<p>ApolloLander was created by Seb Lee-Delisle. R.E.A.C.T. is independent and is not endorsed by its creator. The
flights here use this project's own version of the game's physics.</p>
<details><summary>ApolloLander license (MIT)</summary><pre>@@LICENSE@@</pre></details>
</main>
<script>
@@CODE@@
</script>
<script>
const records = @@DATA@@;
const flights = records.map((record) => ApolloReplay.replayRecord(
  () => ApolloPhysics.createSimulation({ lockedCamera: true }), record));
const canvases = [...document.querySelectorAll("canvas")];
flights.forEach((flight, i) => {
  document.querySelector(`[data-check="${i}"]`).textContent = flight.comparison.matched
    ? "Checked: it ended the same way here." : "CHECK FAILED: it ended differently here.";
});
const STEPS_PER_SECOND = 400;   // the simulator's own pace is 60
const line = (context, points, colour, width) => {
  context.beginPath();
  points.forEach(([x, y], i) => (i ? context.lineTo(x, y) : context.moveTo(x, y)));
  context.strokeStyle = colour; context.lineWidth = width; context.stroke();
};
function drawFlight(context, flight, step) {
  const { geometry } = flight.frames[step];
  const at = (p) => ApolloRender.project(p.x, p.y, geometry.camera);   // the camera is locked, so old positions stay valid
  const centre = (frame) => {
    const points = frame.geometry.lander.flat().map(at);
    return [0, 1].map((k) => points.reduce((sum, p) => sum + p[k], 0) / points.length);
  };
  ApolloRender.drawScene(context, flight.map, geometry);
  line(context, flight.map.points.map(at), "#8d9ac4", 4);
  line(context, [[geometry.zone.x1, geometry.zone.y], [geometry.zone.x2, geometry.zone.y]]
    .map(([x, y]) => at({ x, y })), "#d6de7a", 9);
  flight.path ||= flight.frames.map(centre);
  line(context, flight.path.slice(0, step + 1), "#5fb0ff", 4);
  const [x, y] = flight.path[step];
  context.beginPath(); context.arc(x, y, 38, 0, 2 * Math.PI);
  context.strokeStyle = "#ffffff"; context.lineWidth = 4; context.stroke();
}
let started = null;
function draw(now) {
  if (started === null) started = now;
  const step = Math.floor((now - started) / 1000 * STEPS_PER_SECOND);   // each flight stops on its last frame
  flights.forEach((flight, i) => {
    drawFlight(canvases[i].getContext("2d"), flight, Math.min(step, flight.frames.length - 1));
  });
  if (flights.some((flight) => step < flight.frames.length)) requestAnimationFrame(draw);
  else started = undefined;
}
document.getElementById("again").addEventListener("click", () => {
  const idle = started === undefined;
  started = null;
  if (idle) requestAnimationFrame(draw);
});
window.demoState = () => ({ matched: flights.map((f) => f.comparison.matched), finished: started === undefined });
requestAnimationFrame(draw);
</script>
</body></html>
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=ROOT / "runs" / "plain-demo", help="a new folder")
    args = parser.parse_args(argv)
    out = args.out.resolve()
    if out.exists():
        print(f"{out} already exists; choose a new folder with --out", file=sys.stderr)
        return 2
    out.mkdir(parents=True)
    target = out / "index.html"
    target.write_text(page(fly(), practise(out)), encoding="utf-8")
    print(f"Done. Open this file in a web browser:\n  {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
