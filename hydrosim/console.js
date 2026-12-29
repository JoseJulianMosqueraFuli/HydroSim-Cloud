"use strict";
const $ = id => document.getElementById(id);
const format = number => number.toLocaleString("es-CO", {maximumFractionDigits: 3});
const node = (tag, text) => {
  const element = document.createElement(tag);
  element.textContent = text;
  return element;
};
const base = "/lab/runs";
let data, selected, comparison, byStation;
const post = json => ({
  method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(json)
});

async function request(path, options) {
  const response = await fetch(path, options);
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || "El servicio no respondió.");
  return value;
}

async function busy(message, operation) {
  const controls = [$("history"), ...document.querySelectorAll("fieldset")];
  controls.forEach(c => c.disabled = true);
  $("status").className = "";
  $("status").textContent = message;
  try {
    await operation();
    $("status").textContent = "";
  } catch (error) {
    $("status").className = "error";
    $("status").textContent = error.message;
    $("status").scrollIntoView({block:"nearest"});
  } finally {
    controls.forEach(c => c.disabled = false);
  }
}

async function refresh(id) {
  const {runs} = await request(base);
  $("empty").hidden = runs.length > 0;
  $("lab").hidden = !runs.length;
  if (!runs.length) return;
  $("history").replaceChildren(...runs.map(run => {
    const time = new Date(run.created_at).toLocaleString("es-CO", {dateStyle:"short",timeStyle:"short"});
    return new Option(time + " · " + run.run_id.slice(0, 7), run.run_id);
  }));
  if (id) $("history").value = id;
  await inspect();
}

async function inspect() {
  $("simulation").hidden = $("incomplete").hidden = $("report").hidden = true;
  $("counts").replaceChildren();
  $("parity").textContent = "";
  selected = comparison = null;
  const path = base + "/" + $("history").value;
  data = await request(path);
  const q = data.quality;
  $("report").href = path + "/report";
  $("report").hidden = false;
  $("parity").textContent = "✓ Python y SQLite coinciden";
  $("parity").title = "SHA-256 · " + data.gold_sha256;
  for (const [title, value] of [
    ["Entradas",q.received],["Válidas",q.accepted],["Duplicadas",q.duplicates],
    ["Rechazadas",q.rejected],["Series de 24 h",data.sql.complete_days]
  ]) {
    const card = node("div", title);
    card.prepend(node("strong",format(value)));
    $("counts").append(card);
  }
  $("incomplete").hidden = !!data.series.length;
  if (!data.series.length) return;
  byStation = new Map();
  for (const row of data.series) {
    const key = row.station_id + " · " + row.reach;
    if (!byStation.has(key)) byStation.set(key, []);
    byStation.get(key).push(row);
  }
  $("station").replaceChildren(...Array.from(byStation.keys(), s => new Option(s,s)));
  $("simulation").hidden = false;
  chooseStation();
}

function chooseStation() {
  const rows = byStation.get($("station").value);
  $("day").replaceChildren(...rows.map(r => new Option(r.day,r.day)).reverse());
  chooseDay();
}
function chooseDay() {
  selected = byStation.get($("station").value).find(r => r.day === $("day").value);
  comparison = null;
  const model = data.models.find(r => r.station_id === selected.station_id && r.reach === selected.reach);
  $("model").textContent = model
    ? "Error medio absoluto en " + model.test_days + " días de prueba · Tendencia " +
      format(model.trend_mae_cms) + " m³/s · Día anterior " + format(model.persistence_mae_cms) + " m³/s."
    : "El experimento de ML necesita al menos ocho días consecutivos.";
  render();
}

function plot(lines, ceiling) {
  const svg = $("chart"), w = svg.clientWidth, h = svg.clientHeight;
  if (!w || !h) return;
  svg.replaceChildren();
  svg.setAttribute("viewBox", [0,0,w,h].join(" "));
  const left = 64, bottom = h-32;
  const x = i => left + (w-left-14) * i / 24;
  const y = value => bottom - (bottom-22)*value/ceiling;
  function add(tag, attributes, text) {
    const el = document.createElementNS("http://www.w3.org/2000/svg",tag);
    for (const [key,value] of Object.entries(attributes)) el.setAttribute(key,value);
    if (text !== undefined) el.textContent = text;
    svg.append(el);
    return el;
  }
  for (let i=0; i<=4; i++) {
    const value = ceiling*i/4;
    const tick = value.toLocaleString("es-CO",{notation:value >= 100000 ? "compact" : "standard", maximumFractionDigits:2});
    add("line",{x1:left, x2:x(24), y1:y(value), y2:y(value), stroke:"#dce6e7"});
    add("text",{x:left-8,y:y(value)+4,"text-anchor":"end",fill:"#536e7b"},tick);
    add("text",{x:x(i*6),y:bottom+21,"text-anchor":"middle",fill:"#536e7b"},i*6+"h");
  }
  lines.forEach((values,index) => {
    const color = index ? "#ae490e" : "#007668";
    const pts = values.map((v,i) => [x(i),y(v)].join(","));
    // Hourly flows are constant in each interval. Storage is shown at its boundaries.
    const path = comparison ? "M"+pts.join(" L") :
      "M"+pts[0] + values.map((v,i) => " V"+y(v)+" H"+x(i+1)).join("");
    add("path",{d:path+" L"+x(24)+","+bottom+" L"+left+","+bottom+" Z", fill:color,opacity:0.07});
    add("path",{d:path,fill:"none",stroke:color,"stroke-width":2.7,"stroke-linejoin":"round",
      "stroke-dasharray":index?"7 4":"none"});
    values.forEach((v,i) => {
      const point = add("circle",{cx:x(i),cy:y(v),r:2.6,fill:color});
      point.appendChild(document.createElementNS(svg.namespaceURI,"title")).textContent =
        i + " h · " + format(v) + (comparison ? " m³" : " m³/s");
    });
  });
}

function draw() {
  if (!selected) return;
  if (comparison) {
    const lines = comparison.map(s => [s.parameters.initial_m3,...s.result.steps.map(p=>p.storage_m3)]);
    plot(lines, comparison[0].parameters.capacity_m3);
  } else {
    const values = selected.inflow_cms;
    plot([values], Math.max(0.004, Math.max(...values)*1.12));
  }
}

function render() {
  $("comparison").hidden = !comparison;
  $("legend").replaceChildren();
  if (!comparison) {
    $("plotTitle").textContent = "Caudal de entrada · m³/s";
    const values = selected.inflow_cms;
    $("explain").textContent = "Media de " + format(values.reduce((s,v)=>s+v,0)/24) +
      " m³/s. Ajusta las salidas A y B para comparar el almacenamiento al final de cada hora.";
  } else {
    $("plotTitle").textContent = "Volumen almacenado · m³";
    comparison.forEach((s,i) => {
      const key = i ? "B" : "A";
      const item = node("span",(i ? "┄ B " : "━ A ") + format(s.parameters.release_cms) + " m³/s");
      item.className = "series"+key;
      $("legend").append(item);
      $("json"+key).href = "/scenarios/" + s.scenario_id;
    });
    const [a,b] = comparison.map(s => s.result);
    const difference = a.final_m3-b.final_m3;
    $("explain").textContent = Math.abs(difference)<0.0005
      ? "Ambas salidas dejan el mismo volumen final. Compara los vertidos y el déficit."
      : (difference>0?"A":"B") + " termina con " + format(Math.abs(difference)) +
        " m³ más de agua que " + (difference>0?"B":"A") + ".";
    $("totals").replaceChildren();
    for (const [label,key] of [["Entrada","inflow_m3"],["Salida efectiva","released_m3"],
      ["Vertido","spill_m3"],["Déficit de salida","shortfall_m3"],["Volumen final","final_m3"],
      ["Error de balance","residual_m3"]]) {
      const row = document.createElement("tr");
      row.append(node("th",label), node("td",format(a[key])), node("td",format(b[key])));
      $("totals").append(row);
    }
  }
  draw();
}

async function simulate(release) {
  const {station_id,reach,day} = selected;
  const params = {station_id,reach,day,capacity_m3:$("capacity").valueAsNumber,
    initial_m3:$("initial").valueAsNumber,release_cms:release};
  let s = await request(base + "/" + data.run_id + "/simulate",post(params));
  for (let i=0;i<50;i++) {
    if (s.status === "SUCCEEDED") return s;
    if (s.status === "FAILED") throw new Error(s.error);
    await new Promise(resolve=>setTimeout(resolve,150));
    s = await request("/scenarios/" + s.scenario_id);
  }
  throw new Error("El escenario sigue en proceso. Consulta /scenarios/" + s.scenario_id);
}

$("load").onsubmit = event => {
  event.preventDefault();
  busy("Validando la muestra…",async () => {
    const run = await request(base,post({days:$("days").valueAsNumber}));
    await refresh(run.run_id);
  });
};
$("choose").onclick = () => $("file").click();
$("file").onchange = () => {
  const file = $("file").files[0];
  if (!file) return;
  $("file").value = "";
  busy("Procesando el archivo…",async () => {
    if (!file.size || file.size>16*1024*1024) throw new Error("Elige un JSONL entre 1 byte y 16 MiB.");
    const run = await request(base,{method:"POST",headers:{"Content-Type":"application/x-ndjson"},body:file});
    await refresh(run.run_id);
  });
};
$("history").onchange = () => busy("Verificando origen y agregados…", inspect);
$("station").onchange = chooseStation;
$("day").onchange = chooseDay;
$("controls").oninput = () => {
  if (comparison) { comparison = null; render(); }
};
$("controls").onsubmit = event => {
  event.preventDefault();
  busy("Calculando los dos balances…",async () => {
    comparison = [await simulate($("a").valueAsNumber),await simulate($("b").valueAsNumber)];
    render();
    $("plotTitle").scrollIntoView({block:"nearest"});
  });
};

$("search").onsubmit = async event => {
  event.preventDefault();
  const results = $("results");
  const query = new URLSearchParams({q:$("question").value.trim()});
  if ($("exam").value) query.set("exam",$("exam").value);
  results.textContent = "Buscando…";
  const token = query.toString();
  results.dataset.query = token;
  try {
    const value = await request("/lab/advisor?"+token);
    if (results.dataset.query !== token) return;
    results.replaceChildren();
    if (!value.results.length) results.append(node("p","Sin coincidencias suficientes. Prueba otro término o examen."));
    for (const r of value.results) {
      const hit = node("article","");
      hit.append(node("strong",r.exam+" · "+r.heading), node("p",r.excerpt),
        node("small",r.source+" · línea "+r.line));
      results.append(hit);
    }
  } catch (error) { if (results.dataset.query === token) results.textContent = error.message; }
};
document.querySelectorAll(".suggestions button").forEach(button => {
  button.onclick = () => {
    $("question").value = button.textContent;
    $("exam").value = "";
    $("search").requestSubmit();
  };
});
new ResizeObserver(draw).observe($("chart"));
busy("Abriendo el historial…", () => refresh());
