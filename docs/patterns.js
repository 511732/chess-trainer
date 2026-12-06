// Chess Trainer dashboard extras: Stage 3 training plan and Stage 2 patterns.
(function () {
  const bust = "?v=" + Date.now();
  const getJSON = f => fetch(f + bust).then(r => (r.ok ? r.json() : null)).catch(() => null);
  const extras = Promise.all([getJSON("patterns.json"), getJSON("coach.json")]);

  const style = document.createElement("style");
  style.textContent = [
    ".pat-rank{color:var(--muted);margin-right:8px}",
    ".pat-trend{font-size:12px;color:var(--muted);margin-top:8px}",
    ".pat-ex{margin-top:8px;font-size:13px}",
    ".pat-ex summary{color:var(--accent);cursor:pointer}",
    ".pat-ex ul{margin:6px 0 0;padding-left:18px}",
    ".pat-ex li{margin:5px 0}",
    ".pat-note{color:var(--muted);font-size:13px;margin:-4px 0 10px}",
    ".coach-label{display:block;font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);margin-bottom:3px}",
    ".coach-step{margin:10px 0;font-size:14px}",
    ".coach-targets{margin-top:12px;border-top:1px solid var(--line);padding-top:10px}",
    ".coach-target{margin:8px 0 12px;font-size:13px}",
    ".coach-list{margin:8px 0 0;padding-left:18px}",
    ".coach-list li{margin:8px 0}",
    ".coach-rule{margin-top:12px;font-size:14px}",
    ".coach-days{display:flex;gap:6px;margin-top:8px;flex-wrap:wrap}",
    ".coach-day{border:1px solid var(--line);border-radius:8px;padding:4px 6px;font-size:11px;color:var(--muted);text-align:center;min-width:46px}",
    ".coach-day i{display:block;font-style:normal;font-size:14px;min-height:18px}",
    ".coach-day.pass{border-color:var(--good);color:var(--good)}",
    ".coach-day.fail{border-color:var(--bad);color:var(--bad)}",
    ".coach-day.today{outline:1px solid var(--accent)}",
    ".coach-sched td:first-child{white-space:nowrap}"
  ].join("\n");
  document.head.appendChild(style);

  const esc2 = s => String(s ?? "").replace(/[&<>"']/g, c =>
    ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
  const date = ts => new Date(ts * 1000).toLocaleDateString(undefined, {day: "numeric", month: "short", year: "2-digit"});
  const pts = v => (v >= 1 ? v.toFixed(1) : v.toFixed(2));

  // ---- Stage 3: training plan ----
  const step = (name, text) => text ? `<div class="coach-step"><span class="coach-label">${name}</span>${esc2(text)}</div>` : "";

  function targetHTML(t) {
    const state = t.state === "met" ? `<span class="good">✓ Met</span>`
      : t.state === "collecting" ? `<span class="sub">${esc2(t.sampleText)}</span>`
      : `<span class="bad">Not yet</span>`;
    const color = t.state === "met" ? "var(--good)" : "var(--accent)";
    return `<div class="coach-target"><div class="cat-head"><span>${esc2(t.name)}</span>${state}</div>` +
      `<div class="bar" style="margin:6px 0"><div style="width:${Math.max(0, Math.min(100, t.progress || 0))}%;background:${color}"></div></div>` +
      `<div class="sub">Now ${esc2(t.valueText)} · target ${esc2(t.targetText)} · started at ${esc2(t.baseText)}</div></div>`;
  }

  function blockHTML(b, i) {
    const badge = b.status === "passed"
      ? `<span class="badge good">✓ Targets reached</span>`
      : `<span class="badge even">${esc2(b.area)}${b.weeks > 1 ? " · week " + b.weeks : ""}</span>`;
    return `<div class="card"><div class="cat-head"><span class="cat-name"><span class="pat-rank">${i + 1}</span>${esc2(b.title)}</span>${badge}</div>` +
      `<div class="desc">${esc2(b.why)}</div>` +
      step("Learn", b.learn) + step("Drill", b.drill) + step("In your games", b.habit) +
      `<div class="coach-targets"><span class="coach-label">Targets · checked automatically from your games</span>` +
      (b.targets || []).map(targetHTML).join("") + `</div></div>`;
  }

  function todayHTML(t) {
    if (!t) return "";
    let h = `<div class="card"><div class="cat-head"><span class="cat-name">Today · ${esc2(t.label)}</span></div>`;
    if (t.sessions && t.sessions.length) {
      h += `<ul class="coach-list">` + t.sessions.map(s =>
        `<li><b>${esc2(s.kind)}</b> · ${esc2(s.block)} <span class="sub">(${s.minutes} min)</span><div class="sub">${esc2(s.text)}</div></li>`).join("") + `</ul>`;
    } else {
      h += `<div class="desc" style="margin:6px 0 0">No study session today: play, and use this week's habits in your games.</div>`;
    }
    if (t.rule) {
      const mark = {pass: "✓", fail: "✗", none: "–", future: ""};
      h += `<div class="coach-rule"><span class="coach-label">Daily challenge</span>${esc2(t.rule.text)}<div class="coach-days">` +
        t.rule.days.map(d => `<span class="coach-day ${d.state}${d.today ? " today" : ""}">${esc2(d.label)}<i>${mark[d.state] ?? ""}</i></span>`).join("") +
        `</div></div>`;
    }
    return h + `</div>`;
  }

  function scheduleHTML(s) {
    if (!s || !s.length) return "";
    const rows = s.map(d => {
      const items = d.items.length
        ? d.items.map(i => `${esc2(i.kind)} · ${esc2(i.block)} <span class="sub">(${i.minutes} min)</span>`).join("<br>")
        : `<span class="sub">Play day: use this week's habits in your games</span>`;
      const label = d.today ? `<b>${esc2(d.label)}</b>` : esc2(d.label);
      return `<tr${d.past ? ' class="sub"' : ""}><td>${label}</td><td>${items}</td></tr>`;
    }).join("");
    return `<details class="pat-ex card"><summary>Week plan</summary><table class="coach-sched">${rows}</table></details>`;
  }

  function historyHTML(C) {
    const hist = C.history || [], fixed = C.fixed || [];
    if (!hist.length && !fixed.length) return "";
    const word = {passed: "✓ targets reached", fixed: "★ fixed", carried: "→ continued", paused: "paused for now"};
    let h = `<details class="pat-ex card"><summary>Past weeks</summary>`;
    if (fixed.length) {
      h += `<div class="coach-step"><span class="coach-label">Fixed patterns</span>` +
        fixed.map(f => `${esc2(f.title)} <span class="sub">(${esc2(f.date)})</span>`).join("<br>") + `</div>`;
    }
    for (const w of hist.slice().reverse()) {
      h += `<div class="coach-step"><span class="coach-label">${esc2(w.label)}</span>` +
        w.items.map(i => `${esc2(i.title)} · <span class="sub">${word[i.result] || esc2(i.result)}</span>`).join("<br>") + `</div>`;
    }
    return h + `</details>`;
  }

  function coachHTML(C) {
    let h = `<div id="coach"><h2>Your training${C && C.week ? " · " + esc2(C.week.label) : ""}</h2>`;
    if (!C || !C.blocks) return h + `<div class="card empty">Your training plan appears after the next robot run.</div></div>`;
    if (!C.blocks.length) return h + `<div class="card empty">Not enough analyzed games to build a plan yet.</div></div>`;
    if (C.note) h += `<div class="card"><span class="coach-label">Coach's note</span><div>${esc2(C.note).replace(/\n+/g, "<br>")}</div></div>`;
    h += todayHTML(C.today);
    C.blocks.forEach((b, i) => { h += blockHTML(b, i); });
    h += scheduleHTML(C.schedule) + historyHTML(C);
    h += `<div class="legend" style="margin-bottom:6px">Built from your ${esc2(C.cls)} games. Targets are measured on your most recent games since each block began. ` +
      `The robot can't see your lessons or puzzles, so your games are the proof. Chess.com renamed some puzzle themes in 2026: if a theme isn't listed, pick the closest one.</div></div>`;
    return h;
  }

  // ---- Stage 2: patterns ----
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

  function patternsHTML(P, tab) {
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

  async function addExtras(tab) {
    const [P, C] = await extras;
    if (tab !== current) return;
    for (const id of ["coach", "patterns"]) {
      const old = document.getElementById(id);
      if (old) old.remove();
    }
    const first = document.querySelector("#view .card");
    if (first) first.insertAdjacentHTML("afterend", coachHTML(C) + patternsHTML(P, tab));
  }

  const baseRender = render;
  render = function () { baseRender(); addExtras(current); };
})();
