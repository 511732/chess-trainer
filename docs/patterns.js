// Chess Trainer, Stage 2: shows your personal patterns on the dashboard.
(function () {
  const patterns = fetch("patterns.json?v=" + Date.now())
    .then(r => (r.ok ? r.json() : null))
    .catch(() => null);

  const style = document.createElement("style");
  style.textContent = [
    ".pat-rank{color:var(--muted);margin-right:8px}",
    ".pat-trend{font-size:12px;color:var(--muted);margin-top:8px}",
    ".pat-ex{margin-top:8px;font-size:13px}",
    ".pat-ex summary{color:var(--accent);cursor:pointer}",
    ".pat-ex ul{margin:6px 0 0;padding-left:18px}",
    ".pat-ex li{margin:5px 0}",
    ".pat-note{color:var(--muted);font-size:13px;margin:-4px 0 10px}"
  ].join("\n");
  document.head.appendChild(style);

  const esc2 = s => String(s ?? "").replace(/[&<>"']/g, c =>
    ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
  const date = ts => new Date(ts * 1000).toLocaleDateString(undefined, {day: "numeric", month: "short", year: "2-digit"});
  const pts = v => (v >= 1 ? v.toFixed(1) : v.toFixed(2));

  function trend(t) {
    if (!t) return "";
    const look = {better: ["good", "▲ Improving"], worse: ["bad", "▼ Getting worse"]}[t.status] || ["", "Steady"];
    return `<div class="pat-trend"><span class="${look[0]}">${look[1]}</span> · last ${t.games} games: ${t.recent} ${esc2(t.unit)} (before: ${t.before})</div>`;
  }

  function examples(list) {
    if (!list || !list.length) return "";
    const items = list.map(x => {
      const what = x.played
        ? `move ${esc2(x.move)} you played <b>${esc2(x.played)}</b>` +
          (x.best ? `; better was <b>${esc2(x.best)}</b>` : "") + ` (−${x.loss}% win chance)`
        : esc2(x.text);
      return `<li><a href="${esc2(x.url)}" target="_blank" rel="noopener">${date(x.end)}</a> · ${what}</li>`;
    }).join("");
    return `<details class="pat-ex"><summary>Recent examples</summary><ul>${items}</ul></details>`;
  }

  function card(f, i, strength) {
    const badge = strength
      ? `<span class="badge good">+${pts(f.impact)} pts / 10 games</span>`
      : `<span class="badge bad">−${pts(f.impact)} pts / 10 games</span>`;
    const rank = strength ? "" : `<span class="pat-rank">${i + 1}</span>`;
    return `<div class="card"><div class="cat-head"><span class="cat-name">${rank}${esc2(f.title)}</span>${badge}</div>` +
      `<div class="desc" style="margin-bottom:0">${esc2(f.text)}</div>${trend(f.trend)}${strength ? "" : examples(f.examples)}</div>`;
  }

  function build(P, tab) {
    const c = P && P.classes ? P.classes[tab] : null;
    let h = `<div id="patterns"><h2>Your top patterns</h2>`;
    if (!c) {
      return h + `<div class="card empty">Pattern analysis hasn't run for these games yet. It runs at the end of every robot run.</div></div>`;
    }
    if (!c.ready) {
      return h + `<div class="card empty">Patterns appear after ${c.need} more analyzed games of this type.</div></div>`;
    }
    h += `<div class="pat-note">Ranked by what each costs you, in points per 10 games. Based on ${c.games} games: you average ${c.mpg[0]} mistakes a game, your opponents ${c.mpg[1]}.</div>`;
    if (!c.findings.length) h += `<div class="card empty">Nothing stands out clearly yet. More games will sharpen the picture.</div>`;
    c.findings.forEach((f, i) => { h += card(f, i, false); });
    if (c.strengths.length) {
      h += `<h2>Your strengths</h2>`;
      c.strengths.forEach((f, i) => { h += card(f, i, true); });
    }
    if (c.profile.length) {
      h += `<h2>Mistake profile · per 10 games</h2><div class="card"><table><tr><th>Type</th><th class="num">You</th><th class="num">Opponents</th><th class="num">Avg cost</th></tr>`;
      for (const p of c.profile) {
        const cls = p.me > p.opp * 1.2 ? "bad" : p.me * 1.2 < p.opp ? "good" : "";
        h += `<tr><td>${esc2(p.name)}</td><td class="num ${cls}">${p.me.toFixed(1)}</td><td class="num">${p.opp.toFixed(1)}</td><td class="num">${p.cost == null ? "–" : Math.round(p.cost) + "%"}</td></tr>`;
      }
      h += `</table><div class="legend">One mistake can count under several types. Avg cost is the average drop in your win chance.</div></div>`;
    }
    return h + `</div>`;
  }

  async function addPatterns(tab) {
    const P = await patterns;
    if (tab !== current) return;
    const old = document.getElementById("patterns");
    if (old) old.remove();
    const first = document.querySelector("#view .card");
    if (first) first.insertAdjacentHTML("afterend", build(P, tab));
  }

  const baseRender = render;
  render = function () { baseRender(); addPatterns(current); };
})();
