#!/usr/bin/env python3
"""Local photo review tool for maintainers. Binds to 127.0.0.1 only.

Run:  python scripts/review_server.py [--port 8770]
Then open http://127.0.0.1:8770/ . Decisions save immediately to
data/photos/review.json. manifest.jsonl is never modified.
"""
import argparse
import datetime
import glob
import http.server
import json
import mimetypes
import os
import tempfile
import threading
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "data" / "photos" / "candidates" / "manifest.jsonl"
CANDIDATES = ROOT / "data" / "photos" / "candidates"
REVIEW = ROOT / "data" / "photos" / "review.json"
SPECIES = ROOT / "site" / "data" / "species.json"

FEATURE_CHOICES = ["foliage", "bark", "twig", "bud", "flower", "fruit", "form"]
ALL_FEATURES = FEATURE_CHOICES + ["unclassified"]
DECISIONS = ["approved", "rejected", "unsure", "unreviewed"]
IMG_EXT = {".jpg", ".jpeg", ".png"}
MAX_BODY = 10000

LOCK = threading.Lock()


def load_manifest():
    rows = {}
    if MANIFEST.exists():
        for line in MANIFEST.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                rows[str(row["candidate_id"])] = row
    return rows


def load_review():
    if not REVIEW.exists():
        return {}
    return json.loads(REVIEW.read_text(encoding="utf-8") or "{}")


def save_review(data):
    REVIEW.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(REVIEW.parent), prefix=".review-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True, ensure_ascii=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, REVIEW)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def local_file(row):
    """Path to the downloaded thumbnail for a manifest row, or None."""
    slug = row["species"].lower().replace(" ", "_")
    folder = CANDIDATES / slug / row["feature"]
    cid = str(row["candidate_id"])
    matches = [p for p in folder.glob(glob.escape(cid) + ".*")
               if p.is_file() and p.suffix.lower() in IMG_EXT]
    return sorted(matches)[0] if matches else None


def species_names():
    if not SPECIES.exists():
        return {}
    return {s["scientific_name"]: s["id"] for s in json.loads(SPECIES.read_text(encoding="utf-8"))}


def api_data():
    manifest = load_manifest()
    review = load_review()
    candidates = []
    for cid, row in manifest.items():
        if row.get("status") != "unreviewed":
            continue
        dec = review.get(cid, {})
        candidates.append({
            "candidate_id": cid,
            "species": row["species"],
            "manifest_feature": row["feature"],
            "feature": dec.get("feature") or row["feature"],
            "decision": dec.get("decision") or "unreviewed",
            "reviewed_at": dec.get("reviewed_at"),
            "title": row.get("title") or "",
            "description": row.get("description") or "",
            "author": row.get("author") or "",
            "credit": row.get("credit") or "",
            "organization": row.get("organization") or "",
            "license": row.get("license_short") or "",
            "license_url": row.get("license_url") or "",
            "source_name": row.get("source_name") or "",
            "source_url": row.get("source_url") or "",
            "date_taken": row.get("date_taken") or "",
            "thumb": ("/thumb/" + cid) if local_file(row) else None,
        })
    candidates.sort(key=lambda c: (c["species"], c["feature"], c["candidate_id"]))
    species = sorted({c["species"] for c in candidates})
    return {"species": species, "features": ALL_FEATURES,
            "feature_choices": FEATURE_CHOICES, "candidates": candidates}


def api_decision(body):
    manifest = load_manifest()
    cid = str(body.get("candidate_id", ""))
    if cid not in manifest:
        return 400, {"error": "unknown candidate_id"}
    decision = body.get("decision")
    if decision is not None and decision not in DECISIONS:
        return 400, {"error": "bad decision"}
    feature = body.get("feature")
    if feature is not None and feature not in ALL_FEATURES:
        return 400, {"error": "bad feature"}
    original = manifest[cid]["feature"]
    with LOCK:
        review = load_review()
        cur = review.get(cid, {})
        new_dec = decision if decision is not None else (cur.get("decision") or "unreviewed")
        new_feat = feature or cur.get("feature") or original
        now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        if new_dec == "unreviewed" and new_feat == original:
            review.pop(cid, None)
        else:
            review[cid] = {"decision": new_dec, "feature": new_feat,
                           "reviewer": "maintainer", "reviewed_at": now}
        save_review(review)
    entry = review.get(cid, {"decision": "unreviewed", "feature": original})
    return 200, {"candidate_id": cid, **entry}


PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Photo review</title>
<style>
body { font-family: Georgia, "Times New Roman", serif; color: #000; background: #fff; margin: 0; padding: 16px 24px; font-size: 15px; line-height: 1.4; }
h1 { font-size: 22px; font-weight: normal; margin: 0 0 4px; }
h2 { font-size: 19px; font-weight: normal; font-style: italic; margin: 28px 0 4px; border-bottom: 1px solid #000; padding-bottom: 2px; }
h3 { font-size: 15px; font-weight: bold; margin: 14px 0 6px; }
a { color: #0000ee; }
p.help, p.note { margin: 4px 0 10px; font-size: 13px; }
#bar { border-top: 1px solid #000; border-bottom: 1px solid #000; padding: 8px 0; display: flex; flex-wrap: wrap; gap: 14px; align-items: center; position: sticky; top: 0; background: #fff; }
#bar label { font-size: 13px; }
#counter { margin-left: auto; font-size: 14px; }
select, button { font: inherit; font-size: 13px; color: #000; background: #fff; border: 1px solid #000; border-radius: 0; padding: 3px 8px; }
button { cursor: pointer; }
button[aria-pressed="true"] { background: #000; color: #fff; }
button.link { border: 0; padding: 0; background: none; color: #0000ee; text-decoration: underline; }
.grid { display: flex; flex-wrap: wrap; gap: 18px 20px; }
.card { width: 220px; border: 1px solid #000; padding: 6px; }
.card:focus { outline: 2px solid #0000ee; outline-offset: 1px; }
.thumbbtn { display: block; width: 220px; height: 220px; padding: 0; border: 0; background: #fff; }
.thumbbtn img { width: 220px; height: 220px; object-fit: contain; display: block; }
.nofile { width: 220px; height: 220px; border: 1px dashed #000; display: flex; align-items: center; justify-content: center; font-size: 13px; }
.meta { font-size: 12px; margin: 6px 0 0; }
.desc { font-size: 13px; margin: 2px 0 6px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.status { font-size: 12px; margin: 0 0 6px; }
.actions { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-bottom: 6px; }
.actions button { padding: 2px 7px; }
.feat { font-size: 12px; display: flex; gap: 6px; align-items: center; }
dialog { border: 1px solid #000; padding: 12px; max-width: 92vw; color: #000; background: #fff; }
dialog img { display: block; max-width: 88vw; max-height: 72vh; }
dialog p { font-size: 13px; margin: 6px 0 0; }
</style>
</head>
<body>
<h1>Photo review</h1>
<p class="help">Click a thumbnail for the larger image and source. Tab to a card, then press a (approve), r (reject) or u (unsure). Decisions save at once to data/photos/review.json.</p>
<div id="bar">
  <label>Species <select id="f-species"></select></label>
  <label>Status <select id="f-status">
    <option value="all">all</option>
    <option value="unreviewed">unreviewed</option>
    <option value="approved">approved</option>
    <option value="rejected">rejected</option>
    <option value="unsure">unsure</option>
  </select></label>
  <label>Feature <select id="f-feature"></select></label>
  <span id="counter"></span>
</div>
<div id="sheet"></div>
<dialog id="dlg">
  <form method="dialog" style="margin:0 0 8px; text-align:right"><button>Close</button></form>
  <img id="dimg" alt="">
  <div id="dcap"></div>
</dialog>
<script>
var FEATURES = ["foliage", "bark", "twig", "bud", "flower", "fruit", "form", "unclassified"];
var SEVEN = FEATURES.slice(0, 7);
var DATA = null;
var FOCUS = null;
var $ = function (id) { return document.getElementById(id); };

function el(tag, props, kids) {
  var n = document.createElement(tag);
  props = props || {};
  Object.keys(props).forEach(function (k) {
    var v = props[k];
    if (v === false || v === null || v === undefined) return;
    if (k === "text") n.textContent = v;
    else if (k === "on") Object.keys(v).forEach(function (ev) { n.addEventListener(ev, v[ev]); });
    else if (v === true) n.setAttribute(k, "");
    else n.setAttribute(k, String(v));
  });
  (kids || []).forEach(function (c) { if (c) n.appendChild(c); });
  return n;
}

function label(d) { return d.charAt(0).toUpperCase() + d.slice(1); }

async function load() {
  var r = await fetch("/api/data");
  DATA = await r.json();
  var sp = $("f-species");
  sp.appendChild(el("option", { value: "", text: "all" }));
  DATA.species.forEach(function (s) { sp.appendChild(el("option", { value: s, text: s })); });
  var ft = $("f-feature");
  ft.appendChild(el("option", { value: "", text: "all" }));
  FEATURES.forEach(function (f) { ft.appendChild(el("option", { value: f, text: f })); });
  ["f-species", "f-status", "f-feature"].forEach(function (id) { $(id).addEventListener("change", render); });
  render();
}

function filtered() {
  var sp = $("f-species").value, st = $("f-status").value, ft = $("f-feature").value;
  return DATA.candidates.filter(function (c) {
    return (!sp || c.species === sp) && (st === "all" || c.decision === st) && (!ft || c.feature === ft);
  });
}

function counts() {
  var n = { approved: 0, rejected: 0, unsure: 0, unreviewed: 0 };
  DATA.candidates.forEach(function (c) { n[c.decision] = (n[c.decision] || 0) + 1; });
  return n;
}

function card(c) {
  var dec = c.decision;
  var thumb = c.thumb
    ? el("button", { type: "button", class: "thumbbtn", title: "Enlarge", on: { click: function () { openDlg(c); } } },
        [el("img", { src: c.thumb, alt: c.title || "", loading: "lazy" })])
    : el("div", { class: "nofile", text: "No local image" });
  var acts = el("div", { class: "actions" }, [
    el("button", { type: "button", text: "Approve (a)", "aria-pressed": dec === "approved", on: { click: function () { save(c.candidate_id, { decision: "approved" }); } } }),
    el("button", { type: "button", text: "Reject (r)", "aria-pressed": dec === "rejected", on: { click: function () { save(c.candidate_id, { decision: "rejected" }); } } }),
    el("button", { type: "button", text: "Unsure (u)", "aria-pressed": dec === "unsure", on: { click: function () { save(c.candidate_id, { decision: "unsure" }); } } }),
    dec !== "unreviewed" ? el("button", { type: "button", class: "link", text: "clear", on: { click: function () { save(c.candidate_id, { decision: "unreviewed" }); } } }) : null
  ]);
  var opts = SEVEN.slice();
  if (opts.indexOf(c.feature) < 0) opts.push(c.feature);
  var sel = el("select", { "aria-label": "Feature" }, opts.map(function (f) {
    return el("option", { value: f, text: f, selected: f === c.feature });
  }));
  sel.addEventListener("change", function () { save(c.candidate_id, { feature: sel.value }); });
  var desc = c.description || c.title || "";
  var meta = [c.license, c.author].filter(Boolean).join(" · ");
  return el("article", { class: "card", tabindex: "0", "data-cid": c.candidate_id }, [
    thumb,
    el("p", { class: "meta", text: meta }),
    el("p", { class: "desc", title: desc, text: desc }),
    el("p", { class: "status", text: "Status: " + label(dec) }),
    acts,
    el("label", { class: "feat" }, [el("span", { text: "Feature" }), sel])
  ]);
}

function render() {
  var list = filtered();
  var y = window.scrollY;
  var sheet = $("sheet");
  sheet.replaceChildren();
  var n = counts();
  $("counter").textContent = n.approved + " approved, " + n.rejected + " rejected, " + n.unsure + " unsure, " + n.unreviewed + " unreviewed";
  var groups = {};
  list.forEach(function (c) {
    groups[c.species] = groups[c.species] || {};
    (groups[c.species][c.feature] = groups[c.species][c.feature] || []).push(c);
  });
  Object.keys(groups).sort().forEach(function (s) {
    var sec = el("section", null, [el("h2", { text: s })]);
    var order = FEATURES.filter(function (f) { return groups[s][f]; });
    order.forEach(function (f) {
      var items = groups[s][f];
      sec.appendChild(el("h3", { text: f + " (" + items.length + ")" }));
      sec.appendChild(el("div", { class: "grid" }, items.map(card)));
    });
    sheet.appendChild(sec);
  });
  if (!list.length) sheet.appendChild(el("p", { class: "note", text: "No candidates match these filters." }));
  window.scrollTo(0, y);
  if (FOCUS) {
    var target = sheet.querySelector('.card[data-cid="' + FOCUS + '"]');
    FOCUS = null;
    if (target) target.focus({ preventScroll: true });
  }
}

async function save(cid, body) {
  FOCUS = cid;
  body.candidate_id = cid;
  var r = await fetch("/api/decision", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body)
  });
  if (!r.ok) { alert("Save failed: " + (await r.text())); FOCUS = null; return; }
  var entry = await r.json();
  DATA.candidates.forEach(function (c) {
    if (c.candidate_id === cid) { c.decision = entry.decision; c.feature = entry.feature; c.reviewed_at = entry.reviewed_at; }
  });
  render();
}

function openDlg(c) {
  var dlg = $("dlg");
  $("dimg").src = c.thumb;
  $("dimg").alt = c.title;
  var cap = $("dcap");
  cap.replaceChildren(
    el("p", { text: c.title }),
    el("p", { text: "Species: " + c.species + " · Feature: " + c.feature }),
    el("p", { text: "License: " + c.license + (c.license_url ? " (" + c.license_url + ")" : "") }),
    el("p", { text: "Author: " + c.author + (c.credit ? " · Credit: " + c.credit : "") + (c.organization ? " · " + c.organization : "") }),
    el("p", { text: "Taken: " + (c.date_taken || "unknown") }),
    el("p", null, [el("a", { href: c.source_url, target: "_blank", rel: "noopener noreferrer", text: "Source: " + (c.source_name || "Commons") })])
  );
  dlg.showModal();
}

document.addEventListener("keydown", function (e) {
  if (e.altKey || e.ctrlKey || e.metaKey) return;
  if ($("dlg").open) return;
  var t = e.target;
  if (!t || !t.closest || t.closest("select,input,textarea,dialog")) return;
  var card = t.closest(".card");
  if (!card) return;
  var map = { a: "approved", r: "rejected", u: "unsure" };
  var d = map[e.key.toLowerCase()];
  if (!d) return;
  e.preventDefault();
  save(card.getAttribute("data-cid"), { decision: d });
});

load();
</script>
</body>
</html>
"""


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "PhotoReview"
    port = 8770

    def log_message(self, fmt, *args):
        pass

    def _host_ok(self):
        allowed = {"127.0.0.1:%d" % self.port, "localhost:%d" % self.port}
        return self.headers.get("Host", "") in allowed

    def _send(self, status, ctype, payload):
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, status, obj):
        self._send(status, "application/json; charset=utf-8", json.dumps(obj, ensure_ascii=False))

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, "text/plain", "forbidden")
        path = urllib.parse.urlsplit(self.path).path
        if path == "/":
            return self._send(200, "text/html; charset=utf-8", PAGE)
        if path == "/api/data":
            return self._json(200, api_data())
        if path.startswith("/thumb/"):
            cid = urllib.parse.unquote(path[len("/thumb/"):])
            row = load_manifest().get(cid)
            f = local_file(row) if row else None
            if not f:
                return self._send(404, "text/plain", "not found")
            ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
            return self._send(200, ctype, f.read_bytes())
        return self._send(404, "text/plain", "not found")

    def do_POST(self):
        if not self._host_ok():
            return self._send(403, "text/plain", "forbidden")
        if urllib.parse.urlsplit(self.path).path != "/api/decision":
            return self._send(404, "text/plain", "not found")
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            return self._json(415, {"error": "expected application/json"})
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length > MAX_BODY:
            return self._json(413, {"error": "body too large"})
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._json(400, {"error": "bad json"})
        if not isinstance(body, dict):
            return self._json(400, {"error": "bad json"})
        status, obj = api_decision(body)
        return self._json(status, obj)


def main():
    ap = argparse.ArgumentParser(description="Local photo review server (127.0.0.1 only).")
    ap.add_argument("--port", type=int, default=8770)
    args = ap.parse_args()
    Handler.port = args.port
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print("Photo review at http://127.0.0.1:%d/  (Ctrl-C to stop)" % args.port)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
