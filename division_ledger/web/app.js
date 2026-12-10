"use strict";
const $ = (id) => document.getElementById(id);
const fmt = (n) => Number(n).toLocaleString("en-GB");
const gbp = (p, decimals = 0) =>
  new Intl.NumberFormat("en-GB", {
    style: "currency",
    currency: "GBP",
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  }).format(p / 100);
const pretty = (day) =>
  day && /^\d{4}-\d{2}-\d{2}/.test(day)
    ? new Date(day.slice(0, 10) + "T12:00:00Z").toLocaleDateString("en-GB", {
        day: "numeric",
        month: "short",
        year: "numeric",
        timeZone: "UTC",
      })
    : "Date unrecorded";
const palette = [
  "#147858",
  "#b75330",
  "#3d64a2",
  "#855097",
  "#9d7616",
  "#247d88",
  "#a83f67",
  "#596c2f",
  "#616197",
  "#865b45",
];
const parties = {
  "published total only": "#9ba59f",
  labour: "#c63742",
  "labour (co-op)": "#c63742",
  conservative: "#3179ba",
  "liberal democrat": "#dc9b13",
  "liberal democrats": "#dc9b13",
  "scottish national party": "#d6be21",
  snp: "#d6be21",
  "green party": "#498744",
  "reform uk": "#21a8b7",
  independent: "#737c83",
  "party unrecorded": "#a4aaa6",
  "democratic unionist party": "#aa562d",
  "plaid cymru": "#4a8e6f",
  liberal: "#d99a1e",
};
const partyColour = (name) => {
  const key = (name || "Party unrecorded").toLowerCase();
  if (parties[key]) return parties[key];
  let seed = 0;
  for (const c of key) seed = (seed * 31 + c.charCodeAt(0)) | 0;
  return "hsl(" + Math.abs(seed % 360) + " 43% 44%)";
};
function el(tag, txt, cls) {
  const n = document.createElement(tag);
  if (txt !== undefined) n.textContent = txt;
  if (cls) n.className = cls;
  return n;
}
function dot(c) {
  const n = el("i", undefined, "dot");
  n.style.background = c;
  n.setAttribute("aria-hidden", "true");
  return n;
}
function btn(label, fn, cls) {
  const b = el("button", label, cls);
  b.type = "button";
  b.onclick = fn;
  return b;
}
function link(url, text) {
  let addr;
  try {
    addr = new URL(url);
  } catch {
    return el("span", "—");
  }
  if (!["http:", "https:"].includes(addr.protocol)) return el("span", "—");
  const a = el("a", text);
  a.href = addr.href;
  a.target = "_blank";
  a.rel = "noopener noreferrer";
  return a;
}
function empty(target, text) {
  target.replaceChildren(el("p", text, "empty"));
}
function stat(label, value) {
  const n = el("div", undefined, "stat");
  n.append(el("strong", value), el("span", label));
  return n;
}
function debounce(fn) {
  let timer;
  return () => {
    clearTimeout(timer);
    timer = setTimeout(fn, 180);
  };
}
async function api(path, params = {}) {
  const r = await fetch("/api/" + path + "?" + new URLSearchParams(params));
  if (!r.ok) {
    let msg = "Request failed (" + r.status + ").";
    try {
      msg = (await r.json()).error || msg;
    } catch {}
    throw new Error(msg);
  }
  return await r.json();
}
function report(e) {
  $("error").textContent = e.message;
  $("error").hidden = false;
}
const safe =
  (fn) =>
  (...args) =>
    Promise.resolve()
      .then(() => {
        $("error").hidden = true;
        return fn(...args);
      })
      .catch(report);
function paged(target, page, length, back, next, size) {
  target.replaceChildren();
  if (length <= size) return;
  const prev = btn("Previous", back),
    more = btn("Next", next);
  prev.disabled = page === 0;
  more.disabled = (page + 1) * size >= length;
  target.append(
    prev,
    el(
      "span",
      page * size +
        1 +
        "–" +
        Math.min(length, (page + 1) * size) +
        " of " +
        fmt(length),
    ),
    more,
  );
}
let selected = [],
  events = [],
  moneyPage = 0,
  ballotPage = 0,
  votePage = 0,
  activeVote = "",
  voteData = null,
  monthly = true;
let searchSeq = 0,
  donationSeq = 0,
  votesSeq = 0,
  detailSeq = 0;
let interestPage = 0,
  interestSeq = 0,
  connectionSeq = 0,
  connectionPage = 0,
  paths = [];
const readStore = () => {
  try {
    return JSON.parse(localStorage.getItem("division-ledger.members.v1"));
  } catch {
    return null;
  }
};
function persist() {
  try {
    localStorage.setItem(
      "division-ledger.members.v1",
      JSON.stringify(selected),
    );
  } catch {}
}
function nextColour() {
  return (
    palette.find((c) => !selected.some((m) => m.colour === c)) ||
    "hsl(" + ((selected.length * 137) % 360) + " 55% 40%)"
  );
}
function serviceYears(periods) {
  if (!periods?.length) return "Service dates unrecorded";
  return periods
    .map(({ start, end }) => {
      const first = start.slice(0, 4),
        last = end ? end.slice(0, 4) : "present";
      return first === last ? first : first + "–" + last;
    })
    .join(", ");
}
function renderMembers() {
  $("member-count").textContent = selected.length;
  $("selected-list").replaceChildren();
  for (const m of selected) {
    const row = el("div", undefined, "selection"),
      remove = btn("×", () => {
        selected = selected.filter((x) => x.id !== m.id);
        persist();
        renderMembers();
        safe(loadMoney)();
        safe(searchMembers)();
      });
    remove.setAttribute("aria-label", "Remove " + m.name);
    const label = el("span", m.name);
    if (m.service?.length) label.append(el("small", serviceYears(m.service)));
    row.append(dot(m.colour), label, remove);
    $("selected-list").append(row);
  }
  if (!selected.length)
    $("selected-list").append(
      el("p", "Choose members using the search above.", "note"),
    );
  if ($("declarations").open) safe(loadDeclarations)();
  safe(loadRegisterGraph)();
}

async function loadDeclarations(reset = true) {
  if (reset) interestPage = 0;
  const seq = ++interestSeq,
    out = $("interest-rows");
  const data = await api("interests", {
    ids: selected.map((m) => m.id).join(","),
    q: $("interest-query").value,
    offset: interestPage * 20,
  });
  if (seq !== interestSeq) return;
  out.replaceChildren();
  for (const d of data.results) {
    const item = el("article", undefined, "evidence"),
      head = el("div", undefined, "declaration-heading"),
      day = el(
        d.display_date ? "time" : "span",
        d.display_date
          ? d.date_label + " " + pretty(d.display_date)
          : "Date unrecorded",
      );
    if (d.display_date) day.dateTime = d.display_date;
    head.append(
      el("strong", d.name + " · " + (d.category || "Register entry")),
      day,
    );
    item.append(
      head,
      declarationBody(d.fields),
      link(d.source_url, "Source declaration"),
    );
    out.append(item);
  }
  if (!data.results.length) empty(out, "No matching registered interests.");
  const pager = $("interest-pager");
  pager.replaceChildren();
  if (interestPage || data.more) {
    const previous = btn("Previous", () => {
        interestPage--;
        safe(loadDeclarations)(false);
      }),
      next = btn("Next", () => {
        interestPage++;
        safe(loadDeclarations)(false);
      });
    previous.disabled = interestPage === 0;
    next.disabled = !data.more;
    pager.append(previous, el("span", "Page " + (interestPage + 1)), next);
  }
}
function declarationBody(fields) {
  const body = el("div", undefined, "declaration-body");
  let list = null;
  for (const field of fields || []) {
    if (!field.label) {
      list = null;
      body.append(el("p", field.value));
      continue;
    }
    if (!list) {
      list = el("dl");
      body.append(list);
    }
    const row = el("div");
    row.append(el("dt", field.label), el("dd", field.value));
    list.append(row);
  }
  return body;
}
async function searchMembers(offset = 0) {
  const seq = ++searchSeq,
    term = $("member-query").value.trim(),
    out = $("member-results");
  if (!offset) out.replaceChildren();
  if (!term) return;
  const rows = await api("members", { q: term, offset });
  if (seq !== searchSeq) return;
  for (const m of rows) {
    const already = selected.some((x) => x.id === m.id),
      b = btn(
        m.name + (already ? " · selected" : ""),
        () => {
          selected.push({
            id: m.id,
            name: m.name,
            colour: nextColour(),
            service: m.service_periods,
          });
          persist();
          renderMembers();
          $("member-query").value = "";
          out.replaceChildren();
          ++searchSeq;
          safe(loadMoney)();
        },
        "member-result",
      );
    b.disabled = already;
    const service = el(
      "small",
      "Commons · " + serviceYears(m.service_periods),
      "mp-service",
    );
    service.title = (m.service_periods || [])
      .map((p) => p.start + " – " + (p.end || "present"))
      .join(", ");
    b.append(
      service,
      el("small", [m.constituency, m.party].filter(Boolean).join(" · ")),
    );
    out.append(b);
  }
  if (!rows.length && !offset)
    out.append(el("p", "No matching members.", "note"));
  if (rows.length === 40) {
    const more = btn(
      "More matches",
      () => {
        more.remove();
        safe(searchMembers)(offset + rows.length);
      },
      "text-btn",
    );
    out.append(more);
  }
}
function plottedDate() {
  if ($("date-basis").value === "received") return ["receipt date", "Received"];
  return $("source").value === "commission"
    ? ["reporting date", "Reported"]
    : ["registration date", "Registered"];
}
async function loadMoney() {
  const seq = ++donationSeq;
  const data = await api("donations", {
    ids: selected.map((m) => m.id).join(","),
    source: $("source").value,
    basis: $("date-basis").value,
    from: $("money-from").value,
    to: $("money-to").value,
  });
  if (seq !== donationSeq) return;
  events = data.events;
  $("date-column").textContent = plottedDate()[1];
  moneyPage = 0;
  const counted = events.filter((e) => e.day && e.amount_pence !== null);
  $("money-stats").replaceChildren(
    stat("Dated value", gbp(counted.reduce((s, e) => s + e.amount_pence, 0))),
    stat("Dated records with values", fmt(counted.length)),
    stat("Members compared", fmt(selected.length)),
  );
  $("records-caption").textContent =
    ($("source").value === "commission"
      ? "Personal recipients matched to these MPs."
      : "Declarations of donations and support.") +
    " " +
    fmt(data.undated) +
    " records without a usable " +
    plottedDate()[0] +
    " for the selection.";
  $("record-count").textContent = fmt(events.length);
  timeline();
  renderMoneyTable();
}
const ns = "http://www.w3.org/2000/svg";
function svg(tag, attrs = {}, text) {
  const n = document.createElementNS(ns, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
  if (text !== undefined) n.textContent = text;
  return n;
}
function chartAxes(
  plot,
  { from, to, lo, hi, steps = 4, left, format, label, xTicks },
) {
  const W = Math.max(350, Math.min(1100, plot.clientWidth || 780)),
    H = W < 480 ? 210 : 240,
    L = left || (W < 480 ? 57 : 68),
    R = 15,
    T = 13,
    B = 32,
    pw = W - L - R,
    ph = H - T - B;
  const x = (t) => L + ((t - from) / (to - from)) * pw,
    y = (v) => T + ((hi - v) / (hi - lo)) * ph;
  const image = svg("svg", {
    viewBox: "0 0 " + W + " " + H,
    role: "img",
    "aria-label": label,
  });
  for (let i = 0; i <= steps; i++) {
    const a = lo + ((hi - lo) * i) / steps;
    const ly = y(a);
    image.append(
      svg("line", {
        x1: L,
        x2: W - R,
        y1: ly,
        y2: ly,
        stroke: "#dce5df",
        "stroke-dasharray": "3 4",
      }),
    );
    image.append(
      svg(
        "text",
        {
          x: L - 7,
          y: ly + 4,
          "text-anchor": "end",
          fill: "#536760",
          "font-size": 12,
        },
        format(a),
      ),
    );
  }
  const tickCount = W < 500 ? 3 : 5;
  const ticks = xTicks
    ? xTicks(tickCount)
    : Array.from({ length: tickCount }, (_, i) => {
        const t = from + ((to - from) * i) / (tickCount - 1);
        const years = (to - from) / 31557600000;
        return [
          t,
          new Date(t).toLocaleDateString(
            "en-GB",
            years > 4
              ? { year: "numeric" }
              : years > 0.22
                ? { month: "short", year: "2-digit" }
                : { day: "numeric", month: "short" },
          ),
        ];
      });
  for (const [t, tickLabel] of ticks) {
    const cx = x(t);
    image.append(
      svg(
        "text",
        {
          x: cx,
          y: H - 8,
          "text-anchor":
            cx - L < 30 ? "start" : W - R - cx < 30 ? "end" : "middle",
          fill: "#536760",
          "font-size": 12,
        },
        tickLabel,
      ),
    );
  }
  return { image, x, y };
}
function timeline() {
  const plot = $("timeline");
  plot.replaceChildren();
  $("money-legend").replaceChildren();
  for (const m of selected) {
    const l = el("span");
    l.append(dot(m.colour), document.createTextNode(m.name));
    $("money-legend").append(l);
  }
  $("timeline-caption").textContent = monthly
    ? "Monthly totals by " + plottedDate()[0] + " · GBP"
    : "Individual donations by " + plottedDate()[0] + " · GBP";
  const valid = events.filter((e) => e.day && e.amount_pence !== null);
  if (!valid.length) {
    empty(
      plot,
      selected.length
        ? "No dated amounts for this selection."
        : "Select an MP to plot their donations.",
    );
    return;
  }
  const series = new Map(selected.map((m) => [m.id, new Map()]));
  let from = Infinity,
    to = -Infinity,
    peak = 0,
    low = 0;
  for (const e of valid) {
    const key = monthly ? e.day.slice(0, 7) + "-01" : e.day,
      t = Date.parse(key + "T12:00:00Z"),
      bucket = series.get(e.member_id);
    if (!Number.isFinite(t) || !bucket) continue;
    if (monthly) bucket.set(t, (bucket.get(t) || 0) + e.amount_pence);
    else {
      if (!bucket.has(t)) bucket.set(t, []);
      bucket.get(t).push(e.amount_pence);
    }
    from = Math.min(from, t);
    to = Math.max(to, t);
  }
  if (from === Infinity) {
    empty(plot, "No dated amounts for this selection.");
    return;
  }
  const lineMonths = [];
  if (monthly) {
    for (
      let d = new Date(from);
      d.getTime() <= to;
      d.setUTCMonth(d.getUTCMonth() + 1)
    )
      lineMonths.push(d.getTime());
  }
  if (from === to) {
    from -= 15 * 86400000;
    to += 15 * 86400000;
  }
  for (const s of series.values())
    for (const val of s.values())
      for (const v of Array.isArray(val) ? val : [val]) {
        peak = Math.max(peak, v);
        low = Math.min(low, v);
      }
  const currency = new Intl.NumberFormat("en-GB", {
    style: "currency",
    currency: "GBP",
    notation: "compact",
    maximumFractionDigits: 1,
  });
  const { image, x, y } = chartAxes(plot, {
    from,
    to,
    lo: low < 0 ? low * 1.05 : 0,
    hi: Math.max(peak, 100) * 1.08,
    label: $("timeline-caption").textContent,
    format: (n) => currency.format(n / 100),
  });
  for (const m of selected) {
    const bucket = series.get(m.id);
    if (monthly) {
      const points = lineMonths.map((t) => [x(t), y(bucket.get(t) || 0)]);
      image.append(
        svg("polyline", {
          points: points.map((p) => p.join(",")).join(" "),
          fill: "none",
          stroke: m.colour,
          "stroke-width": 2,
          "stroke-linejoin": "round",
        }),
      );
    }
    for (const [t, vv] of bucket) {
      for (const val of Array.isArray(vv) ? vv : [vv]) {
        const c = svg("circle", {
          cx: x(t),
          cy: y(val),
          r: monthly ? 3.3 : 4.5,
          fill: m.colour,
          "fill-opacity": monthly ? 1 : 0.75,
          stroke: "white",
          "stroke-width": 1,
        });
        c.append(
          svg(
            "title",
            {},
            m.name +
              " · " +
              pretty(new Date(t).toISOString()) +
              " · " +
              gbp(val, 2),
          ),
        );
        image.append(c);
      }
    }
  }
  plot.append(image);
}
function renderMoneyTable() {
  const body = $("money-table").tBodies[0];
  body.replaceChildren();
  const names = new Map(selected.map((m) => [m.id, m]));
  for (const d of events.slice(moneyPage * 15, (moneyPage + 1) * 15)) {
    const row = el("tr"),
      member = names.get(d.member_id),
      mc = el("td", undefined, "member-cell");
    mc.append(
      dot(member?.colour || "#999"),
      document.createTextNode(member?.name || d.member_id),
    );
    const donor = el("td", d.donor || "See declaration");
    if (d.description) donor.title = d.description;
    const src = el("td");
    src.append(link(d.url, "Record"));
    row.append(
      el("td", pretty(d.day)),
      mc,
      donor,
      el(
        "td",
        d.amount_pence === null ? "Unquantified" : gbp(d.amount_pence, 2),
        "numeric",
      ),
      src,
    );
    body.append(row);
  }
  if (!events.length) {
    const r = el("tr"),
      c = el("td", "No matching donation records.");
    c.colSpan = 5;
    r.append(c);
    body.append(r);
  }
  paged(
    $("money-pager"),
    moneyPage,
    events.length,
    () => {
      moneyPage--;
      renderMoneyTable();
    },
    () => {
      moneyPage++;
      renderMoneyTable();
    },
    15,
  );
}
async function searchVotes(reset = true) {
  if (reset) votePage = 0;
  const seq = ++votesSeq;
  const result = await api("divisions", {
    q: $("vote-query").value,
    from: $("vote-from").value,
    to: $("vote-to").value,
    offset: votePage * 30,
  });
  if (seq !== votesSeq) return;
  const out = $("vote-results");
  out.replaceChildren();
  for (const d of result.results) {
    const b = btn(d.title, () => safe(loadVote)(d.id), "vote-option");
    b.dataset.id = d.id;
    b.setAttribute("aria-pressed", String(d.id === activeVote));
    b.append(
      el(
        "small",
        pretty(d.held_on) + (d.number ? " · Division " + d.number : ""),
      ),
    );
    out.append(b);
  }
  const pager = $("vote-pager");
  pager.replaceChildren();
  if (votePage || result.more) {
    const p = btn("Previous", () => {
        votePage--;
        safe(searchVotes)(false);
      }),
      n = btn("Next", () => {
        votePage++;
        safe(searchVotes)(false);
      });
    p.disabled = !votePage;
    n.disabled = !result.more;
    pager.append(p, el("span", "Page " + (votePage + 1)), n);
  }
  if (!result.results.length) {
    empty(out, "No divisions match these filters.");
    ++detailSeq;
    activeVote = "";
    voteData = null;
    renderVote();
    return;
  }
  if (!result.results.some((d) => d.id === activeVote))
    await loadVote(result.results[0].id);
}
async function loadVote(id) {
  const seq = ++detailSeq;
  const data = await api("division", { id });
  if (seq !== detailSeq) return;
  activeVote = id;
  voteData = data;
  ballotPage = 0;
  $("ballot-query").value = "";
  for (const b of $("vote-results").children)
    b.setAttribute("aria-pressed", String(b.dataset.id === id));
  renderVote();
  if ($("connections").open) await loadConnections();
}
async function loadConnections() {
  const seq = ++connectionSeq;
  if (!activeVote) {
    paths = [];
    renderConnections();
    return;
  }
  const data = await api("connections", {
    id: activeVote,
    source: $("connection-source").value,
  });
  if (seq !== connectionSeq) return;
  paths = data.paths;
  connectionPage = 0;
  $("connection-note").textContent = data.build
    ? "Corporate Investigator build " +
      data.build +
      ". Each path connects a voting MP to a company donation received by the division date. The score counts shared SIC codes in this company snapshot."
    : "No company snapshot has been indexed.";
  if (data.investigator_url && paths.length)
    $("connection-note").append(
      " ",
      link(data.investigator_url, "Open Corporate Investigator"),
    );
  renderConnections();
}
function renderConnections() {
  const out = $("connection-rows");
  out.replaceChildren();
  for (const p of paths.slice(connectionPage * 10, (connectionPage + 1) * 10)) {
    const item = el("article", undefined, "evidence"),
      trace = el("ol", undefined, "trace");
    trace.setAttribute("aria-label", "Donation and industry connection");
    const member = el("li"),
      donor = el("li"),
      industry = el("li");
    member.append(el("strong", p.name), el("small", p.position));
    const companyReference = el("small", "Company "),
      companyNumber = el("span", p.company_number);
    companyReference.append(companyNumber);
    donor.append(
      el("strong", p.donor || p.company_number),
      companyReference,
      el(
        "small",
        (p.amount_pence === null ? "Unquantified" : gbp(p.amount_pence, 2)) +
          " · " +
          pretty(p.received_on),
      ),
    );
    if (navigator.clipboard) {
      const copy = btn(
        "Copy company number",
        async () => {
          try {
            await navigator.clipboard.writeText(p.company_number);
            copy.textContent = "Company number copied";
          } catch {
            const range = document.createRange();
            range.selectNodeContents(companyNumber);
            const selection = window.getSelection();
            selection.removeAllRanges();
            selection.addRange(range);
          }
        },
        "text-btn",
      );
      donor.append(copy);
    }
    industry.append(
      el("strong", p.codes.join(", ")),
      el(
        "small",
        p.score + " shared SIC " + (p.score === 1 ? "code" : "codes"),
      ),
    );
    trace.append(member, donor, industry);
    item.append(trace, link(p.source_url, "Donation record"));
    out.append(item);
  }
  if (!paths.length)
    empty(out, "No dated company donations match this vote and source.");
  paged(
    $("connection-pager"),
    connectionPage,
    paths.length,
    () => {
      connectionPage--;
      renderConnections();
    },
    () => {
      connectionPage++;
      renderConnections();
    },
    10,
  );
}
function renderVote() {
  const d = voteData?.division;
  for (const id of [
    "division-link",
    "vote-stats",
    "vote-chart",
    "party-legend",
    "sic-list",
    "party-totals",
  ])
    $(id).replaceChildren();
  $("division-title").textContent = d?.title || "Choose a division";
  $("division-date").textContent = d
    ? pretty(d.held_on) + (d.number ? " · Division " + d.number : "")
    : "";
  $("vote-note").textContent = "";
  $("sic-count").textContent = d ? fmt(voteData.sectors.length) : "";
  $("motion-body").textContent =
    d?.motion || "The source supplies the division title.";
  const sources = $("motion-sources");
  sources.replaceChildren();
  for (const passage of voteData?.evidence || []) {
    const item = el("article", undefined, "evidence");
    item.append(
      el("strong", passage.title || passage.kind.replaceAll("_", " ")),
      el("p", passage.text),
      link(passage.source_url, passage.source),
    );
    sources.append(item);
  }
  if (!d) {
    if ($("connections").open) safe(loadConnections)();
    renderBallots();
    return;
  }
  const sr = link(d.source_url, d.source);
  sr.className = "source-link";
  $("division-link").append(sr);
  const counts = structuredClone(voteData.counts),
    parties = Object.keys(counts).sort(
      (a, b) => sum(counts[b]) - sum(counts[a]),
    );
  function sum(o) {
    return Object.values(o).reduce((a, b) => a + b, 0);
  }
  function total(side) {
    return parties.reduce((n, p) => n + (counts[p][side] || 0), 0);
  }
  const ay = d.official_ayes ?? (total("Aye") || null),
    no = d.official_noes ?? (total("No") || null),
    margin = ay !== null && no !== null ? ay - no : null;
  $("vote-stats").append(
    stat(
      d.official_ayes === null ? "Named Ayes" : "Published Ayes",
      ay === null ? "—" : fmt(ay),
    ),
    stat(
      d.official_noes === null ? "Named Noes" : "Published Noes",
      no === null ? "—" : fmt(no),
    ),
    stat(
      "Vote margin",
      margin === null ? "—" : (margin > 0 ? "+" : "") + fmt(margin),
    ),
  );
  const gaps = {
    Aye: Math.max(
      0,
      (d.official_ayes ?? 0) - total("Aye") - voteData.both_lobbies,
    ),
    No: Math.max(
      0,
      (d.official_noes ?? 0) - total("No") - voteData.both_lobbies,
    ),
  };
  if (gaps.Aye || gaps.No) {
    counts["Published total only"] = gaps;
    parties.push("Published total only");
  }
  const groups = [
    "Aye",
    "No",
    "Abstain",
    "No vote recorded",
    ...["Majority", "Minority"].filter((s) => total(s) > 0),
  ];
  const max = Math.max(1, ...groups.map(total));
  for (const s of groups) {
    const row = el("div"),
      head = el("div", undefined, "bar-head"),
      n = total(s);
    head.append(
      el("strong", s === "Abstain" ? "Recorded abstentions" : s),
      el("span", n ? fmt(n) : "None recorded"),
    );
    const track = el("div", undefined, "bar-track");
    track.setAttribute("aria-label", s + " · " + n);
    for (const p of parties) {
      const v = counts[p][s] || 0;
      if (!v) continue;
      const seg = el("span", undefined, "bar-seg");
      seg.style.width = (v / max) * 100 + "%";
      seg.style.background = partyColour(p);
      seg.title = p + " · " + s + " · " + v;
      track.append(seg);
    }
    row.append(head, track);
    $("vote-chart").append(row);
  }
  for (const p of parties) {
    const part = el("span");
    part.append(dot(partyColour(p)), document.createTextNode(p));
    part.title = Object.entries(counts[p])
      .map(([s, n]) => s + " " + n)
      .join(" · ");
    $("party-legend").append(part);
  }
  const partyTable = $("party-totals"),
    header = partyTable.createTHead().insertRow(),
    body = partyTable.createTBody();
  for (const label of ["Party", ...groups, "Tellers"]) {
    const th = el("th", label);
    th.scope = "col";
    header.append(th);
  }
  for (const p of parties) {
    const row = body.insertRow(),
      name = el("th", p);
    name.scope = "row";
    row.append(name);
    for (const side of groups)
      row.append(el("td", fmt(counts[p][side] || 0), "numeric"));
    row.append(
      el(
        "td",
        fmt((counts[p]["Aye teller"] || 0) + (counts[p]["No teller"] || 0)),
        "numeric",
      ),
    );
  }
  const tellers = total("Aye teller") + total("No teller");
  $("vote-note").textContent =
    (d.withdrawn_on
      ? "Removed from the Commons Votes catalogue on " +
        pretty(d.withdrawn_on) +
        ". "
      : "") +
    "Abstentions include explicitly recorded abstentions and MPs listed in both lobbies." +
    (gaps.Aye || gaps.No
      ? " Grey segments show the balance of the published total."
      : "") +
    (tellers ? " " + fmt(tellers) + " tellers are listed separately." : "");
  $("sic-caption").textContent =
    voteData.review === "Candidates"
      ? "Candidate SIC codes, with the reason for each match."
      : voteData.review + " · Companies House SIC";
  for (const s of voteData.sectors) {
    const row = el("div", undefined, "sic-row"),
      c = btn(s.code, () => {
        $("vote-query").value = s.code;
        safe(searchVotes)();
      }),
      text = el("div", s.label);
    text.append(el("small", s.method + " · " + s.rationale));
    if (s.source_url) text.append(link(s.source_url, "Evidence for this link"));
    row.append(c, text);
    $("sic-list").append(row);
  }
  renderBallots();
}
function renderBallots() {
  const t = $("ballot-query").value.toLowerCase(),
    rows = (voteData?.ballots || []).filter((b) =>
      (b.name + " " + b.party + " " + b.position).toLowerCase().includes(t),
    ),
    body = $("ballot-table").tBodies[0];
  body.replaceChildren();
  for (const b of rows.slice(ballotPage * 20, (ballotPage + 1) * 20)) {
    const r = el("tr"),
      p = el("td"),
      marker = dot(partyColour(b.party));
    marker.style.marginRight = "6px";
    p.append(marker, document.createTextNode(b.party));
    r.append(
      el("td", b.name),
      p,
      el("td", b.position + (b.proxy ? " · proxy" : "")),
    );
    body.append(r);
  }
  if (!rows.length) {
    const r = el("tr"),
      c = el("td", "No matching named votes.");
    c.colSpan = 3;
    r.append(c);
    body.append(r);
  }
  paged(
    $("ballot-pager"),
    ballotPage,
    rows.length,
    () => {
      ballotPage--;
      renderBallots();
    },
    () => {
      ballotPage++;
      renderBallots();
    },
    20,
  );
}
function route() {
  const votes = location.hash === "#votes";
  if (location.hash === "#declarations") $("declarations").open = true;
  $("members-view").hidden = votes;
  $("votes-view").hidden = !votes;
  for (const [id, active] of [
    ["nav-members", !votes],
    ["nav-votes", votes],
  ]) {
    if (active) $(id).setAttribute("aria-current", "page");
    else $(id).removeAttribute("aria-current");
  }
  if (votes && !voteData) safe(searchVotes)();
  if (!votes) {
    timeline();
    renderRegisterPlot();
  }
}
async function init() {
  const saved = readStore();
  selected = Array.isArray(saved)
    ? saved.filter(
        (x) =>
          typeof x?.id === "string" &&
          typeof x.name === "string" &&
          typeof x.colour === "string",
      )
    : (await api("examples")).map((m, i) => ({ ...m, colour: palette[i] }));
  if (selected.length) {
    const profiles = await api("members", {
      ids: selected.map((m) => m.id).join(","),
    });
    const current = new Map(profiles.map((m) => [m.id, m]));
    for (const member of selected) {
      const profile = current.get(member.id);
      if (profile) {
        member.name = profile.name;
        member.service = profile.service_periods;
      }
    }
  }
  renderMembers();
  window.addEventListener("hashchange", route);
  route();
  $("declarations").ontoggle = () => {
    if ($("declarations").open) safe(loadDeclarations)();
  };
  $("interest-query").oninput = debounce(safe(loadDeclarations));
  $("interest-category").onchange = prepareRegisterGraph;
  for (const metric of ["count", "value", "rate"])
    $("interest-" + metric).onclick = () => chooseRegisterMetric(metric);
  for (const basis of ["edition", "received"])
    $("interest-" + basis).onclick = () => chooseRegisterMetric("value", basis);
  $("graph-edition").onchange = () => updateRegisterMembers();
  $("graph-member").onchange = safe(loadRegisterEntries);
  $("register-drill").ontoggle = () => {
    if ($("register-drill").open) safe(loadRegisterEntries)();
  };
  $("connections").ontoggle = () => {
    if ($("connections").open) safe(loadConnections)();
  };
  $("connection-source").onchange = safe(loadConnections);
  $("member-query").oninput = debounce(safe(searchMembers));
  $("source").onchange = $("date-basis").onchange = safe(loadMoney);
  $("money-from").onchange = $("money-to").onchange = () => {
    safe(loadMoney)();
    safe(loadRegisterGraph)();
  };
  $("reset-money").onclick = () => {
    $("money-from").value = $("money-to").value = "";
    safe(loadMoney)();
    safe(loadRegisterGraph)();
  };
  for (const [id, mode] of [
    ["monthly", true],
    ["individual", false],
  ])
    $(id).onclick = () => {
      monthly = mode;
      $("monthly").setAttribute("aria-pressed", String(mode));
      $("individual").setAttribute("aria-pressed", String(!mode));
      timeline();
    };
  $("vote-query").oninput = debounce(safe(searchVotes));
  $("vote-from").onchange = $("vote-to").onchange = () => safe(searchVotes)();
  $("clear-votes").onclick = () => {
    $("vote-query").value = $("vote-from").value = $("vote-to").value = "";
    safe(searchVotes)();
  };
  $("ballot-query").oninput = () => {
    ballotPage = 0;
    renderBallots();
  };
  window.addEventListener(
    "resize",
    debounce(() => {
      if (!$("members-view").hidden) {
        timeline();
        renderRegisterPlot();
      }
    }),
  );
  const info = await api("status");
  $("register-scope").textContent =
    fmt(info.editions) +
    " register editions · " +
    fmt(info.ec) +
    " Commission records";
  $("vote-scope").textContent =
    fmt(info.votes) +
    " divisions · " +
    (info.first_vote || "").slice(0, 4) +
    "–" +
    (info.latest_vote || "").slice(0, 4);
  await loadMoney();
}
safe(init)();
