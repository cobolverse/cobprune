import { $, $$, esc, cobol, cobolLine, editor, json, loadPython } from "./kit.js";

const site = await json("data/site.json");
$("[data-commit]").textContent = site.commit.slice(0, 7);
$("[data-commit]").href = `https://github.com/cobolverse/cobprune/commit/${site.commit}`;
$("#pick").innerHTML = site.examples.map((e, i) => `<option value="${i}">${e.name}</option>`).join("");

const LEAF = `<svg viewBox="0 0 26 22" aria-hidden="true"><path d="M1 21C2 8 11 1 25 1c-1 13-8 20-24 20z"/></svg>`;
const status = $("#status");
let result, example, pruned = false, python, last = 0;

const src = editor($("#src"), { label: "COBOL source", onChange: analyze, wait: 350 });

/** Start Python on the first edit: the examples were analysed when the page was built. */
function start() {
  return python ??= (async () => {
    const py = await loadPython();
    for (const f of ["cobprune.py", "engine.py"]) py.FS.writeFile(f, await (await fetch(f)).text());
    return py.pyimport("engine");
  })();
}

async function analyze(text) {
  const mine = ++last, known = site.examples.find((e) => e.text === text);
  example = known;
  if (known) return show(known.result);
  if (!python) status.textContent = "Starting Python…";
  try {
    const engine = await start();
    if (mine === last) show(JSON.parse(engine.look(text)));
  } catch (e) {
    python = undefined;
    status.textContent = "Python didn't load, so only the examples work here.";
    console.warn(e);
  }
}

function show(r) {
  if (r.error) { status.textContent = r.error; $("#cut").disabled = true; return; }
  $("#cut").disabled = false;
  result = r;
  status.textContent = r.summary + ".";
  const byLine = {};
  for (const f of r.findings) if (f.status === "unused") byLine[f.line] = "hit";
  src.mark((n) => byLine[n]);

  // nest the items by level number
  const root = { level: 0, kids: [] }, path = [root];
  let i = 0;
  for (const f of r.findings) {
    const alone = [1, 77, 78, 66].includes(f.level);
    while (path.length > 1 && (alone || path.at(-1).level >= f.level || path.at(-1).level === 88)) path.pop();
    const node = { ...f, kids: [], i: f.status === "unused" ? i++ : 0 };
    path.at(-1).kids.push(node);
    path.push(node);
  }
  const branch = (n) => {
    const dead = n.status === "unused", c = !dead ? "" : `dead ${{ comment: "out", filler: "filler", keep: "kept" }[n.action]}`;
    return `<li class="${c}" style="--i:${n.i}"><button class="item" data-line="${n.line}">${LEAF}<span class="nm"><b>${esc(n.name)}</b></span><span class="why">${dead ? esc(n.action === "keep" ? `unused, but ${n.why}` : "unused") : ""}</span></button>${n.kids.length ? `<ul>${n.kids.map(branch).join("")}</ul>` : ""}</li>`;
  };
  $("#plant").innerHTML = root.kids.map(branch).join("");
  $("#notes").innerHTML = r.notes.map((n) => `<p>${esc(n)}</p>`).join("");
  const now = r.new.split("\n"), old = src.text.split("\n");
  $("#diff").innerHTML = r.diff.map(([m, n]) => `<span class="ln ${{ "-": "del", "+": "add", " ": "" }[m]}" data-m="${m}">${cobolLine((m === "-" ? old : now)[n] ?? "")}</span>`).join("");
}

function flip(on) {
  pruned = on;
  $("#plant").classList.toggle("pruned", on);
  $("#src").hidden = on; $("#diff").hidden = !on;
  $("#cut").textContent = on ? "Put it back" : "Prune it";
  $("#hint").textContent = on ? "what changed" : "edit it";
  status.textContent = on && example ? `GnuCOBOL ran both versions: ${example.check.replace(/^./, (c) => c.toLowerCase())}.` : `${result.summary}.`;
  if (on) $("#diff .del")?.scrollIntoView({ block: "nearest" });
}

$("#cut").addEventListener("click", () => flip(!pruned));
$("#pick").addEventListener("change", (e) => load(+e.target.value));
$("#plant").addEventListener("click", (e) => {
  const b = e.target.closest(".item");
  if (!b) return;
  if (pruned) flip(false);
  src.show(b.dataset.line);
});
function load(i) {
  $("#file").textContent = site.examples[i].name;
  src.set(site.examples[i].text);
  flip(false);
}
load(0);
