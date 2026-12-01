const { JSDOM } = require("jsdom");
const BASE = "http://127.0.0.1:18090/";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let failures = 0;
const check = (name, ok, extra="") => { console.log((ok ? "PASS " : "FAIL ") + name + (ok ? "" : "  -> " + extra)); if (!ok) failures++; };
(async () => {
  const dom = await JSDOM.fromURL(BASE, {
    runScripts: "dangerously", resources: "usable", pretendToBeVisual: true,
    beforeParse(w) { w.fetch = (u, o) => fetch(new URL(u, BASE), o); w.confirm = () => false; },
  });
  const w = dom.window, d = w.document;
  await sleep(1500);
  check("config loaded: quality options built", d.querySelectorAll("#quality option").length >= 5);
  check("short notice shown", d.getElementById("notice").textContent.includes("copyright"));
  // submit WITHOUT ticking the consent box -> server must refuse and UI must show why
  d.getElementById("links").value = "https://www.youtube.com/playlist?list=PLabcdefghijk\nhttps://youtu.be/aaaaaaaaaaa";
  d.getElementById("links").dispatchEvent(new w.Event("input"));
  check("link counter works", d.getElementById("link-count").textContent.startsWith("2 links"), d.getElementById("link-count").textContent);
  d.getElementById("add").click(); await sleep(600);
  check("consent required message", /accept the terms|right to download/.test(d.getElementById("add-msg").textContent), d.getElementById("add-msg").textContent);
  d.getElementById("accept").checked = true;
  d.getElementById("add").click();
  await sleep(500);
  check("queued message", /queued/.test(d.getElementById("add-msg").textContent), d.getElementById("add-msg").textContent);
  for (let i = 0; i < 40 && !/done/.test(d.getElementById("headline").textContent + "") ; i++) await sleep(250);
  await sleep(3500);
  const head = d.getElementById("headline").textContent;
  console.log("headline:", head);
  check("headline shows 6 of 7 done + 1 failed", /6 of 7 done · 1 failed/.test(head), head);
  check("overall bar at ~100%", parseFloat(d.getElementById("overall-bar").style.width) >= 85, d.getElementById("overall-bar").style.width);
  const rows = d.querySelectorAll("#rows tr");
  check("7 rows rendered", rows.length === 7, String(rows.length));
  check("failed row listed first with reason", rows[0].className.includes("s-failed") && /private/i.test(rows[0].textContent), rows[0].textContent);
  const saves = [...d.querySelectorAll("#rows a.btn")];
  check("Save links for finished files", saves.length === 6 && saves.every((a) => a.getAttribute("href").startsWith("/api/files/")), String(saves.length));
  check("ZIP button visible", !d.getElementById("zip").hidden && /6 files/.test(d.getElementById("zip").textContent), d.getElementById("zip").textContent);
  check("retry button shows failed count", /Retry failed \(1\)/.test(d.getElementById("retry").textContent), d.getElementById("retry").textContent);
  // XSS: hostile title/playlist must be inert text
  check("no injected <img>/<b> elements", d.querySelectorAll("#rows img, #rows b").length === 0);
  check("onerror payload never executed", w.__xss === undefined);
  check("hostile title shown as literal text", [...rows].some((r) => r.textContent.includes("<img src=x onerror=window.__xss=1>")));
  check("hostile playlist name shown literally", [...rows].some((r) => r.textContent.includes("List <b>bold</b>")));
  [...d.querySelectorAll("#tabs button")].find((b) => b.textContent === "Failed").click(); await sleep(1500);
  check("Failed filter narrows the table", d.querySelectorAll("#rows tr").length === 1, String(d.querySelectorAll("#rows tr").length));
  [...d.querySelectorAll("#tabs button")].find((b) => b.textContent === "All").click(); await sleep(1200);
  // retry via UI: the single scripted failure is consumed, so the retried item now succeeds
  d.getElementById("retry").click(); await sleep(3000);
  check("retry re-runs only the failed item and finishes everything", /7 of 7 done/.test(d.getElementById("headline").textContent), d.getElementById("headline").textContent);
  check("retry button disabled when nothing failed", d.getElementById("retry").disabled === true);
  w.close();
  console.log(failures ? `\n${failures} FAILED` : "\nALL UI CHECKS PASSED");
  process.exit(failures ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(2); });
