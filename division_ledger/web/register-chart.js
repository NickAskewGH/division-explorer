"use strict";

let registerData = { editions: [], receipts: { months: [] } };
let registerMetric = "count";
let registerValueBasis = "edition";
const lastRegisterPeriod = { edition: "", received: "" };
let registerSeq = 0,
  editionSeq = 0,
  editionRows = [],
  editionPage = 0;

const monthName = new Intl.DateTimeFormat("en-GB", {
  month: "long",
  year: "numeric",
  timeZone: "UTC",
});
const axisMonthName = new Intl.DateTimeFormat("en-GB", {
  month: "short",
  year: "numeric",
  timeZone: "UTC",
});
const compactGBP = new Intl.NumberFormat("en-GB", {
  style: "currency",
  currency: "GBP",
  notation: "compact",
  maximumFractionDigits: 2,
});

function byReceiptMonth() {
  return registerMetric === "value" && registerValueBasis === "received";
}

function registerPeriods() {
  return byReceiptMonth()
    ? registerData.receipts.months
    : registerData.editions;
}

function periodLabel(period) {
  return byReceiptMonth()
    ? monthName.format(new Date(period.id + "-01T12:00:00Z"))
    : pretty(period.day) + (period.partial ? " · partial" : "");
}

function setOptions(select, pairs, preferred) {
  select.replaceChildren(
    ...pairs.map(([value, title]) => new Option(title, value)),
  );
  if (pairs.some(([value]) => value === preferred)) select.value = preferred;
}

async function loadRegisterGraph() {
  const seq = ++registerSeq;
  const range = { from: $("money-from").value, to: $("money-to").value };
  const data = await api("interest-timeline", {
    ids: selected.map((m) => m.id).join(","),
    ...range,
  });
  if (seq !== registerSeq) return;
  registerData = { ...data, range };
  const category = $("interest-category");
  setOptions(
    category,
    [["", "All categories"], ...data.categories.map((c) => [c, c])],
    category.value,
  );
  prepareRegisterGraph();
}

function entryCount(edition, member, category) {
  const observation = edition.members[member];
  if (!observation) return null;
  const count = category
    ? observation.counts[category] || 0
    : Object.values(observation.counts).reduce((total, n) => total + n, 0);
  if (edition.partial && count === 0 && !observation.nil) return null;
  return count;
}

function metricPoint(edition, member, category) {
  const count = entryCount(edition, member, category);
  if (count === null) return null;
  if (registerMetric === "count")
    return {
      value: count,
      label: fmt(count) + (count === 1 ? " entry" : " entries"),
    };
  const obs = edition.members[member];
  const sum = (groups = {}) =>
    category
      ? groups[category] || 0
      : Object.values(groups).reduce((a, b) => a + b, 0);
  const isRate = registerMetric === "rate",
    known = sum(isRate ? obs.rates : obs.valued);
  if (!known && !(obs.nil && !Object.keys(obs.counts).length)) return null;
  const value = sum(isRate ? obs.annual : obs.amounts);
  const label =
    gbp(value, 2) +
    (isRate ? "/year" : "") +
    " · " +
    (known
      ? fmt(known) +
        " of " +
        fmt(count) +
        (count === 1 ? " entry valued" : " entries valued")
      : "explicit nil return");
  return { value, label };
}

function chooseRegisterMetric(metric, basis = registerValueBasis) {
  registerMetric = metric;
  registerValueBasis = basis;
  for (const id of ["count", "value", "rate"])
    $("interest-" + id).setAttribute("aria-pressed", String(id === metric));
  for (const id of ["edition", "received"])
    $("interest-" + id).setAttribute("aria-pressed", String(id === basis));
  $("interest-basis").hidden = metric !== "value";
  const receipts = byReceiptMonth();
  $("interest-category-filter").hidden = receipts;
  $("register-caption").textContent = receipts
    ? "Donations and support grouped by the month each MP received them."
    : "Declaration entries listed for each MP in each register edition.";
  $("graph-period-label").textContent = receipts
    ? "Receipt month"
    : "Register edition";
  $("register-drill-title").textContent = receipts
    ? "Donations behind the graph"
    : "Declarations behind the graph";
  prepareRegisterGraph();
}

function periodHasMember(period, id) {
  return byReceiptMonth()
    ? !!period.members[id]
    : entryCount(period, id, $("interest-category").value) !== null;
}

function prepareRegisterGraph() {
  const periods = registerPeriods().filter((p) =>
    selected.some((m) => periodHasMember(p, m.id)),
  );
  const chooser = $("graph-edition");
  setOptions(
    chooser,
    periods.reverse().map((p) => [p.id, periodLabel(p)]),
    lastRegisterPeriod[byReceiptMonth() ? "received" : "edition"],
  );
  $("register-drill").hidden = !periods.length;
  updateRegisterMembers();
  renderRegisterPlot();
}

function updateRegisterMembers(preferred = $("graph-member").value) {
  const period = registerPeriods().find(
    (p) => p.id === $("graph-edition").value,
  );
  if (period)
    lastRegisterPeriod[byReceiptMonth() ? "received" : "edition"] = period.id;
  const members = selected.filter(
    (m) => period && periodHasMember(period, m.id),
  );
  setOptions(
    $("graph-member"),
    members.map((m) => [m.id, m.name]),
    preferred,
  );
  if ($("register-drill").open) safe(loadRegisterEntries)();
}

function openRegisterPeriod(id, member) {
  $("graph-edition").value = id;
  const drill = $("register-drill");
  updateRegisterMembers(member);
  drill.open = true;
  drill.scrollIntoView({ block: "nearest" });
}

function renderRegisterLegend() {
  for (const member of selected) {
    const label = el("span");
    label.append(dot(member.colour), document.createTextNode(member.name));
    $("register-legend").append(label);
  }
}

function registerScale(low, peak) {
  const target = Math.max(1, (peak - low) / 4),
    power = 10 ** Math.floor(Math.log10(target));
  const step = power * ([1, 2, 5, 10].find((n) => power * n >= target) || 10);
  const lo = Math.floor(low / step) * step,
    hi = Math.max(lo + step, Math.ceil(peak / step) * step);
  return { lo, hi, steps: Math.round((hi - lo) / step) };
}

function renderRegisterPlot() {
  const plot = $("register-plot");
  plot.replaceChildren();
  $("register-legend").replaceChildren();
  $("register-note").textContent = "";
  if (byReceiptMonth()) {
    renderReceiptPlot(plot);
    return;
  }
  const category = $("interest-category").value;
  const editions = registerData.editions;
  let first = -1,
    last = -1,
    peak = 0,
    low = 0;
  for (const [index, edition] of editions.entries()) {
    for (const member of selected) {
      const point = metricPoint(edition, member.id, category);
      if (point === null) continue;
      if (first === -1) first = index;
      last = index;
      peak = Math.max(peak, point.value);
      low = Math.min(low, point.value);
    }
  }
  if (first === -1) {
    empty(
      plot,
      selected.length
        ? registerMetric === "count"
          ? "No register observations for these MPs, dates and category."
          : registerMetric === "rate"
            ? "No annualisable pay rates for these MPs, dates and category."
            : "No reported sterling amounts for these MPs, dates and category."
        : "Select an MP to plot their registered interests.",
    );
    return;
  }
  const time = (edition) => Date.parse(edition.day + "T12:00:00Z");
  let from = time(editions[first]),
    to = time(editions[last]);
  if (from === to) {
    from -= 86400000;
    to += 86400000;
  }
  const unit =
    registerMetric === "count"
      ? "Declaration count"
      : registerMetric === "value"
        ? "Total reported value (£)"
        : "Annualised recurring pay (£/year)";
  const { image, x, y } = chartAxes(plot, {
    from,
    to,
    ...registerScale(low, peak),
    left: registerMetric === "count" ? 36 : 64,
    format:
      registerMetric === "count" ? fmt : (n) => compactGBP.format(n / 100),
    label: unit + " by register edition · " + (category || "all categories"),
  });
  renderRegisterLegend();
  const points = svg("g");
  for (const member of selected) {
    let line = "",
      previousComplete = false;
    for (const edition of editions.slice(first, last + 1)) {
      const point = metricPoint(edition, member.id, category);
      if (point === null) {
        previousComplete = false;
        continue;
      }
      const cx = x(time(edition)),
        cy = y(point.value);
      line +=
        previousComplete && !edition.partial
          ? "H" + cx + "V" + cy + " "
          : "M" + cx + " " + cy + " ";
      previousComplete = !edition.partial;
      const circle = svg("circle", {
        cx,
        cy,
        r: 3.7,
        fill: edition.partial ? "white" : member.colour,
        stroke: member.colour,
        "stroke-width": edition.partial ? 1.8 : 0.6,
      });
      circle.append(
        svg(
          "title",
          {},
          member.name +
            " · " +
            pretty(edition.day) +
            " · " +
            point.label +
            (edition.partial ? " · partial edition" : ""),
        ),
      );
      circle.onclick = () => openRegisterPeriod(edition.id, member.id);
      points.append(circle);
    }
    image.append(
      svg("path", {
        d: line,
        fill: "none",
        stroke: member.colour,
        "stroke-width": 1.8,
      }),
    );
  }
  image.append(points);
  plot.append(image);
  const guide =
    registerMetric === "value"
      ? "Each edition sums reported sterling amounts, including valued benefits. A declaration can appear in successive editions. Gaps mark missing values."
      : registerMetric === "rate"
        ? "Recurring rates are expressed in pounds per year using the declared payment frequency. Gaps mark missing rates."
        : "Gaps mark editions without an observation for that MP.";
  $("register-note").textContent =
    guide +
    " Hollow points mark partial editions. Select a point to read its entries.";
}

function receiptLabel(point) {
  const count = point.entries.length;
  return (
    gbp(point.amount_pence, 2) +
    " · " +
    fmt(count) +
    (count === 1 ? " donation" : " donations")
  );
}

function monthNumber(day) {
  return Number(day.slice(0, 4)) * 12 + Number(day.slice(5, 7)) - 1;
}

function monthTicks(first, last, limit) {
  const count = Math.min(last - first + 1, limit);
  return Array.from({ length: count }, (_, i) => {
    const month =
      first + Math.round(((last - first) * i) / Math.max(1, count - 1));
    const date = new Date(0);
    date.setUTCFullYear(Math.floor(month / 12), month % 12, 1);
    return [month, axisMonthName.format(date)];
  });
}

function renderReceiptPlot(plot) {
  const { months, undated, undated_pence, unvalued } = registerData.receipts;
  const notes = [];
  if (months.length)
    notes.push("Each donation counts once. Select a bar to see its donations.");
  if (undated) {
    const known =
      undated_pence === null
        ? ""
        : " (" + gbp(undated_pence, 2) + " in known value)";
    notes.push(
      "Across all dates, " +
        fmt(undated) +
        (undated === 1 ? " donation lacks" : " donations lack") +
        " a usable receipt date" +
        known +
        ".",
    );
  }
  if (unvalued)
    notes.push(
      fmt(unvalued) +
        (unvalued === 1
          ? " dated donation in this range has"
          : " dated donations in this range have") +
        " no reported value.",
    );
  $("register-note").textContent = notes.join(" ");
  if (!months.length || !selected.length) {
    empty(
      plot,
      selected.length
        ? "No donations with both a receipt date and a sterling value in this date range."
        : "Select an MP to plot their registered interests.",
    );
    return;
  }

  const first = monthNumber(registerData.range.from || months[0].id);
  const last = monthNumber(registerData.range.to || months.at(-1).id);
  let low = 0,
    peak = 0;
  for (const month of months) {
    for (const point of Object.values(month.members)) {
      low = Math.min(low, point.amount_pence);
      peak = Math.max(peak, point.amount_pence);
    }
  }
  const { image, x, y } = chartAxes(plot, {
    from: first - 0.5,
    to: last + 0.5,
    ...registerScale(low, peak),
    left: 64,
    format: (n) => compactGBP.format(n / 100),
    label: "Total donations (£) by receipt month",
    xTicks: (limit) => monthTicks(first, last, limit),
  });
  image.setAttribute("role", "group");
  const groupWidth = Math.min(72, (x(first + 1) - x(first)) * 0.8);
  const slot = groupWidth / selected.length;
  for (const month of months) {
    const center = x(monthNumber(month.id));
    for (const [index, member] of selected.entries()) {
      const point = month.members[member.id];
      if (!point) continue;
      const amount = point.amount_pence;
      const label =
        member.name + " · " + periodLabel(month) + " · " + receiptLabel(point);
      const bar = svg("rect", {
        x: center - groupWidth / 2 + (index + 0.05) * slot,
        y: amount === 0 ? y(0) - 1 : Math.min(y(0), y(amount)),
        width: Math.max(1, slot * 0.9),
        height: Math.max(2, Math.abs(y(0) - y(amount))),
        fill: member.colour,
        role: "button",
        tabindex: 0,
        "aria-label": label,
      });
      bar.append(svg("title", {}, label));
      const open = () => openRegisterPeriod(month.id, member.id);
      bar.onclick = open;
      bar.onkeydown = (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          open();
        }
      };
      image.append(bar);
    }
  }
  plot.append(image);
  renderRegisterLegend();
}

async function loadRegisterEntries() {
  const seq = ++editionSeq,
    member = $("graph-member").value,
    category = $("interest-category").value;
  const period = registerPeriods().find(
    (p) => p.id === $("graph-edition").value,
  );
  $("graph-entries").replaceChildren();
  $("graph-observation").replaceChildren();
  $("graph-pager").replaceChildren();
  editionPage = 0;
  if (!member || !period) return;
  if (byReceiptMonth()) {
    const point = period.members[member];
    editionRows = point.entries;
    $("graph-observation").textContent = receiptLabel(point);
    renderRegisterEntries();
    return;
  }
  const rows = await api("interest-edition", {
    ids: member,
    edition: period.id,
    category,
  });
  if (seq !== editionSeq) return;
  editionRows = rows;
  const observed = period.members[member];
  const number = rows.length;
  let note = number
    ? fmt(number) +
      (number === 1 ? " declaration entry" : " declaration entries")
    : observed.nil && !Object.keys(observed.counts).length
      ? "Explicit nil return"
      : "No entries in this category";
  if (registerMetric !== "count") {
    const point = metricPoint(period, member, category);
    note = point
      ? point.label
      : note +
        " · No usable " +
        (registerMetric === "rate" ? "annual pay rate" : "sterling value");
  }
  $("graph-observation").append(
    document.createTextNode(note + " · "),
    link(period.url, "Original register edition"),
  );
  renderRegisterEntries();
}

function renderRegisterEntries() {
  const out = $("graph-entries");
  out.replaceChildren();
  for (const record of editionRows.slice(
    editionPage * 8,
    (editionPage + 1) * 8,
  )) {
    const item = el("article", undefined, "evidence");
    if (byReceiptMonth()) {
      const registered = record.registered
        ? " · Registered " + pretty(record.registered)
        : "";
      item.append(
        el("strong", record.donor || "Donor unrecorded"),
        el(
          "p",
          gbp(record.amount_pence, 2) +
            " · Received " +
            pretty(record.received) +
            registered,
        ),
        link(record.url, "Source declaration"),
      );
      out.append(item);
      continue;
    }
    const contribution =
      registerMetric === "rate" ? record.annual_pence : record.amount_pence;
    item.append(el("strong", record.category || "Category unrecorded"));
    if (registerMetric !== "count" && contribution !== null)
      item.append(
        el(
          "p",
          gbp(contribution, 2) +
            (registerMetric === "rate" ? "/year" : "") +
            " · " +
            record.value_basis,
        ),
      );
    item.append(declarationBody(record.fields), link(record.url, "Source"));
    out.append(item);
  }
  paged(
    $("graph-pager"),
    editionPage,
    editionRows.length,
    () => {
      editionPage--;
      renderRegisterEntries();
    },
    () => {
      editionPage++;
      renderRegisterEntries();
    },
    8,
  );
}
