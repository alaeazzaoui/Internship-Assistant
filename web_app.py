#!/usr/bin/env python3
"""
Web interface for the internship assistant.

    pip install -r requirements.txt
    python web_app.py                  # then open http://127.0.0.1:5000

Without GEMINI_API_KEY the app runs in demo mode (same pipeline, rule-based answers, no API call).
Environment: GEMINI_API_KEY, MODEL, OFFERS_CSV (default real_offers.csv), PORT (default 5000), FLASK_SECRET,
SERPAPI_KEY (enables the "search the Internet" option: real offers from Google Jobs).
"""
import csv
import functools
import io
import json
import os
import secrets
import tempfile
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from flask import Flask, jsonify, request, send_file, send_from_directory, session

import fetch_offers as fo
import internship_assistant as ia

BASE = Path(__file__).resolve().parent
OFFERS_CSV = os.environ.get("OFFERS_CSV", str(BASE / "real_offers.csv"))
MAX_TOP = 10                      # caps the number of LLM scoring calls per analysis
MAX_QUERIES = 3                   # caps the SerpApi searches per analysis (free plan: 250 / month)

app = Flask(__name__, static_folder=str(BASE / "static"), static_url_path="/static")
app.secret_key = os.environ.get("FLASK_SECRET") or secrets.token_hex(16)
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024        # 5 MB upload limit

# In-memory state, one entry per browser session. Enough for a local / single-instance deployment;
# it is lost when the server restarts.
SESSIONS = {}


class UserError(Exception):
    """A problem with the user's input: shown as is, HTTP 400."""


def has_key():
    return bool(os.environ.get("GEMINI_API_KEY", "").strip())


def default_queries(profile):
    """Search queries built from the CV when the student types none: "stage <skill>" for the first 2 skills."""
    skills = [s for s in profile.get("skills", []) if s.strip()][:2]
    return [f"stage {s}" for s in skills] or ["stage"]


OUT_DIR = BASE / "output"


def web_offers(profile, keywords, city):
    """Real offers from Google Jobs. Returns (offers, source label)."""
    queries = [q.strip() for q in keywords.split(",") if q.strip()][:MAX_QUERIES] or default_queries(profile)
    try:
        found, _ = fo.search_offers(queries, city)
    except fo.SearchError as e:
        raise UserError(str(e))
    offers = [dict(o, id=str(i)) for i, o in enumerate(found, 1)]
    where = fo.search_location(city)
    return offers, "Google Jobs : " + ", ".join(f"« {q} »" for q in queries) + f" ({where})"


def state(create=False):
    sid = session.get("sid")
    if sid not in SESSIONS:
        if not create:
            raise UserError("Analysez d'abord un CV.")
        sid = secrets.token_urlsafe(16)
        session["sid"] = sid
        SESSIONS[sid] = {}
    return SESSIONS[sid]


def api(fn):
    """Turn every failure into a JSON error the interface can display."""
    @functools.wraps(fn)
    def wrapper(*a, **k):
        try:
            return fn(*a, **k)
        except UserError as e:
            return jsonify(error=str(e)), 400
        except SystemExit as e:           # the CLI module reports bad input / API errors with sys.exit
            return jsonify(error=str(e)), 400
        except Exception as e:
            app.logger.exception("request failed")
            return jsonify(error=f"Erreur du modèle ou du serveur : {e or type(e).__name__}"), 502
    return wrapper


def find_offer(st, oid):
    for r in st.get("ranked", []):
        if r["id"] == oid:
            return r
    raise UserError(f"Offre {oid} inconnue.")


def public_offer(r):
    """What the browser receives for one offer (no internal fields)."""
    keys = ["id", "title", "company", "city", "deadline", "apply_url", "description", "score", "matching_skills",
            "missing_skills", "reason", "warning", "error", "pack", "decision"]
    return {k: r.get(k) for k in keys}


# ----------------------------------------------------------------------------------------------
# Pages
# ----------------------------------------------------------------------------------------------
@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/status")
@api
def status():
    st = SESSIONS.get(session.get("sid"), {})
    return jsonify(has_key=has_key(), has_search=bool(fo.serpapi_key()), model=ia.MODEL,
                   offers_file=Path(OFFERS_CSV).name, source=st.get("source"),
                   profile=st.get("profile"), mock=st.get("mock", not has_key()),
                   offers=[public_offer(r) for r in st.get("ranked", [])],
                   rejected=len(st.get("rejected", [])), history=st.get("history", []))


# ----------------------------------------------------------------------------------------------
# 1. CV -> profile -> shortlist -> scores
# ----------------------------------------------------------------------------------------------
@app.post("/api/analyze")
@api
def analyze():
    f = request.files.get("cv")
    if not f or not f.filename:
        raise UserError("Choisissez un fichier CV (.pdf, .docx ou .txt).")
    ext = Path(f.filename).suffix.lower()
    if ext not in ia.CV_EXTENSIONS:
        raise UserError(f"Format {ext or '?'} non pris en charge : utilisez .pdf, .docx ou .txt.")
    mock = request.form.get("mock") == "true" or not has_key()
    city = request.form.get("city", "").strip() or None
    strict = request.form.get("strict") == "true"
    web = request.form.get("web") == "true"
    keywords = request.form.get("keywords", "")
    try:
        top = max(1, min(MAX_TOP, int(request.form.get("top", 5))))
    except ValueError:
        raise UserError("Le nombre d'offres doit être un entier.")

    # read_cv expects a path: write the upload to a temporary file, then delete it (the CV is not kept)
    t0 = time.perf_counter()
    fd, tmp = tempfile.mkstemp(suffix=ext)
    try:
        with os.fdopen(fd, "wb") as out:
            f.save(out)
        cv_text = ia.read_cv(tmp)
    finally:
        os.remove(tmp)

    profile = ia.extract_profile(cv_text, mock)
    t_cv = time.perf_counter() - t0
    t0 = time.perf_counter()
    if web:
        offers, source = web_offers(profile, keywords, city)
    else:
        offers, source = ia.load_offers(OFFERS_CSV), f"fichier {Path(OFFERS_CSV).name}"
    t_search = time.perf_counter() - t0
    t0 = time.perf_counter()
    # a web search is already limited to the city: offers posted for "Maroc" as a whole are kept
    shortlist, rejected = ia.prefilter(offers, profile, None if web else city, top, None, strict)
    t_filter = time.perf_counter() - t0

    def score(o):
        r = {k: v for k, v in o.items() if not k.startswith("_")}
        try:
            r.update(ia.score_offer(profile, o, mock))
        except (SystemExit, Exception) as e:     # one failing offer must not hide the others
            r.update(score=None, matching_skills=[], missing_skills=[], reason="", error=str(e))
        return r

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=1 if mock else 3) as pool:
        ranked = list(pool.map(score, shortlist))
    t_score = time.perf_counter() - t0
    ranked.sort(key=lambda r: -(r["score"] if r["score"] is not None else -1))

    st = state(create=True)
    st.clear()
    timing = ia.log_timing(OUT_DIR, interface="web", event="analyse", cv=f.filename,
                           ai="mock" if mock else ia.MODEL, source=source, offers_read=len(offers),
                           offers_scored=len(ranked), t_cv_s=t_cv, t_search_s=t_search if web else None,
                           t_filter_s=t_filter, t_score_s=t_score)
    st.update(profile=profile, mock=mock, ranked=ranked, rejected=rejected, history=[], source=source, cv=f.filename)
    return jsonify(profile=profile, mock=mock, offers=[public_offer(r) for r in ranked],
                   rejected=len(rejected), total=len(offers), source=source, timing=timing)


# ----------------------------------------------------------------------------------------------
# 2. Application pack + human decision
# ----------------------------------------------------------------------------------------------
@app.post("/api/offers/<oid>/pack")
@api
def make_pack(oid):
    st = state()
    r = find_offer(st, oid)
    t0 = time.perf_counter()
    pack = ia.build_pack(st["profile"], r, st["mock"])
    timing = ia.log_timing(OUT_DIR, interface="web", event="lettre", cv=st.get("cv", ""),
                           ai="mock" if st["mock"] else ia.MODEL, source=f"{r['title']} @ {r['company']}",
                           letters=1, t_letters_s=time.perf_counter() - t0)
    r["pack"] = {k: pack[k] for k in ("cover_letter", "answer_motivation", "answer_strengths", "flags", "form_fields")}
    r["pack"]["seconds"] = timing["t_total_s"]
    r["decision"] = None
    return jsonify(public_offer(r))


@app.post("/api/offers/<oid>/decision")
@api
def decide(oid):
    st = state()
    r = find_offer(st, oid)
    if not r.get("pack"):
        raise UserError("Préparez d'abord la candidature.")
    body = request.get_json(silent=True) or {}
    pack = r["pack"]
    # the student may have edited the texts: keep the edits and re-run the safety check on them
    for k in ("cover_letter", "answer_motivation", "answer_strengths"):
        if isinstance(body.get(k), str) and body[k].strip():
            pack[k] = body[k].strip()
    pack["flags"] = [f"mentions '{s}' which is not in the CV"
                     for s in ia.unknown_skills(" ".join([pack["cover_letter"], pack["answer_motivation"],
                                                          pack["answer_strengths"]]), st["profile"])]
    pack["form_fields"].update(cover_letter=pack["cover_letter"], motivation=pack["answer_motivation"],
                               strengths=pack["answer_strengths"])
    r["decision"] = bool(body.get("approved"))
    return jsonify(public_offer(r))


@app.get("/api/export")
@api
def export_zip():
    st = state()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        rows = io.StringIO()
        w = csv.writer(rows)
        w.writerow(["id", "title", "company", "score", "matching", "missing", "approved", "apply_url"])
        for r in st["ranked"]:
            w.writerow([r["id"], r["title"], r["company"], r["score"], ";".join(r["matching_skills"]),
                        ";".join(r["missing_skills"]), r.get("decision") is True, r["apply_url"]])
            if r.get("decision") is True:
                z.writestr(f"offer_{r['id']}_cover_letter.txt", r["pack"]["cover_letter"])
                z.writestr(f"offer_{r['id']}_form_fields.json",
                           json.dumps(r["pack"]["form_fields"], indent=2, ensure_ascii=False))
        z.writestr("ranking.csv", rows.getvalue())
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True, download_name="candidatures.zip")


# ----------------------------------------------------------------------------------------------
# 3. Chat
# ----------------------------------------------------------------------------------------------
@app.post("/api/chat")
@api
def chat():
    st = state()
    message = ((request.get_json(silent=True) or {}).get("message") or "").strip()
    if not message:
        raise UserError("Message vide.")
    if len(message) > ia.CHAT_MAX_CHARS:
        raise UserError(f"Message trop long (max {ia.CHAT_MAX_CHARS} caractères).")
    ranked = [dict(r, cover_letter=(r.get("pack") or {}).get("cover_letter")) for r in st["ranked"]]
    reply, flags = ia.chat_reply(st["profile"], ranked, st["history"], message, st["mock"])
    st["history"] += [{"role": "user", "text": message}, {"role": "model", "text": reply}]
    return jsonify(reply=reply, flags=flags)


@app.post("/api/chat/reset")
@api
def chat_reset():
    state()["history"] = []
    return jsonify(ok=True)


if __name__ == "__main__":
    print(f"Mode: {'Gemini ' + ia.MODEL if has_key() else 'démo (GEMINI_API_KEY non défini)'} | offres: {OFFERS_CSV}")
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)), debug=False)
