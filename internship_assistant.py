#!/usr/bin/env python3
"""
Internship Application Assistant
--------------------------------
CV  ->  structured profile (GenAI)  ->  filter offers (code)  ->  score offers (GenAI + code check)
    ->  application pack (GenAI + code check)  ->  HUMAN approval  ->  export + form-fill data

Usage:
    python internship_assistant.py --cv my_cv.pdf --offers offers.csv --city Casablanca --top 3
    python internship_assistant.py --cv sample_cv.txt --offers offers.csv --mock      # no API key needed

Environment:
    GEMINI_API_KEY      required unless --mock is used
    MODEL               optional (default: gemini-2.5-flash)
"""
import argparse
import csv
import json
import os
import re
import sys
import urllib.request
import urllib.error
from datetime import date, datetime
from pathlib import Path

MODEL = os.environ.get("MODEL", "gemini-2.5-flash")  
API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

# ----------------------------------------------------------------------------------------------
# Prompts 
# ----------------------------------------------------------------------------------------------
PROMPT_EXTRACT = """You extract structured data from a CV.
Return ONLY valid JSON, no markdown, with exactly these keys:
{"full_name": str, "email": str, "phone": str, "city": str, "education": [str],
 "skills": [str], "languages": [str], "experience": [str], "projects": [str]}
Rules: use ONLY information written in the CV. If something is missing, use "" or [].
Skills must be short normalized names (e.g. "Python", "SQL", "Power BI").

CV:
<<<
{cv_text}
>>>"""

PROMPT_SCORE = """You are a recruiting assistant. Compare the candidate profile with the internship offer.
Return ONLY valid JSON, no markdown:
{"score": int 0-100, "matching_skills": [str], "missing_skills": [str], "reason": str (max 2 sentences)}
Rules: matching_skills must be skills that appear in BOTH the profile and the offer.
Never invent skills that are not in the profile.

PROFILE:
{profile}

OFFER:
{offer}"""

PROMPT_PACK = """You prepare an internship application for the candidate. Return ONLY valid JSON, no markdown:
{"cover_letter": str (150-200 words, professional, first person, same language as the offer),
 "answer_motivation": str (max 60 words), "answer_strengths": str (max 60 words)}
Rules: use ONLY facts from the profile. Do not invent experience, degrees, tools or numbers.
Mention only skills present in the profile. Do not include placeholders like [Name].

PROFILE:
{profile}

OFFER:
{offer}"""


# ----------------------------------------------------------------------------------------------
# LLM access 
# ----------------------------------------------------------------------------------------------
def call_llm(prompt: str, mock_fn=None, max_tokens: int = 8192) -> str:
    """Call the Google Gemini API with the standard library only (no extra install)."""
    if mock_fn is not None:
        return mock_fn()
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        sys.exit("GEMINI_API_KEY is not set. Set it, or run with --mock to test offline.")
    config = {
        "maxOutputTokens": max_tokens,
        "temperature": 0.2,
        "responseMimeType": "application/json",   # makes Gemini return pure JSON
    }
    # Gemini 2.5 "thinking" tokens count against maxOutputTokens and can cut the JSON answer in half.
    # Our tasks are simple, so switch thinking off where the model allows it (2.5 Flash models).
    m = MODEL.lower()
    if "2.5" in m and "pro" not in m:
        config["thinkingConfig"] = {"thinkingBudget": 0}
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}], "generationConfig": config}).encode()
    req = urllib.request.Request(
        API_URL.format(model=MODEL),
        data=body,
        headers={"content-type": "application/json", "x-goog-api-key": key},
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit(f"Gemini API error {e.code}: {e.read().decode('utf-8', 'ignore')[:300]}")
    try:
        cand = data["candidates"][0]
        parts = cand["content"]["parts"]
    except (KeyError, IndexError):
        raise ValueError(f"Gemini returned no text (blocked or empty): {str(data)[:200]}")
    if cand.get("finishReason") == "MAX_TOKENS":
        raise ValueError("Gemini answer was cut off (MAX_TOKENS)")
    return "".join(p.get("text", "") for p in parts)


def parse_json(text: str) -> dict:
    """Strip accidental ```json fences and parse. Raises ValueError if invalid."""
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    return json.loads(text)


def llm_json(prompt, required_keys, mock_fn=None, retries=1):
    """Ask for JSON, validate required keys, retry once with a corrective message (fallback)."""
    last_err = None
    for attempt in range(retries + 1):
        p = prompt if attempt == 0 else prompt + f"\n\nYour previous answer was invalid ({last_err}). Return ONLY valid JSON."
        try:
            data = parse_json(call_llm(p, mock_fn))
            missing = [k for k in required_keys if k not in data]
            if missing:
                raise ValueError(f"missing keys {missing}")
            return data
        except (ValueError, json.JSONDecodeError) as e:
            last_err = str(e)
    raise RuntimeError(f"LLM output invalid after retry: {last_err}")


# ----------------------------------------------------------------------------------------------
# Step 1 - read the CV 
# ----------------------------------------------------------------------------------------------
def read_cv(path: str) -> str:
    p = Path(path)
    if not p.exists():
        sys.exit(f"CV not found: {path}")
    ext = p.suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader
        text = "\n".join((pg.extract_text() or "") for pg in PdfReader(str(p)).pages)
    elif ext == ".docx":
        import docx
        text = "\n".join(par.text for par in docx.Document(str(p)).paragraphs)
    else:
        text = p.read_text(encoding="utf-8")
    if len(text.strip()) < 100:
        sys.exit("The CV has almost no extractable text (scanned PDF?). Use a text-based PDF/DOCX.")
    return text


# ----------------------------------------------------------------------------------------------
# Step 2 - extract profile 
# ----------------------------------------------------------------------------------------------
KNOWN_SKILLS = ["Python", "SQL", "Java", "JavaScript", "React", "Power BI", "Excel", "Pandas",
                "Machine Learning", "Docker", "Git", "HTML", "CSS", "Django", "Flask", "Tableau",
                "TensorFlow", "Linux", "C++", "PHP", "Node.js", "Figma",
                # business / marketing / communication
                "Marketing", "SEO", "Social Media", "Content Creation", "Copywriting", "Canva", "Photoshop",
                "Google Analytics", "Email Marketing", "Public Relations", "Communication", "Sales",
                "Negotiation", "Customer Service", "Project Management",
                # finance / accounting / HR / logistics / engineering
                "Accounting", "Financial Analysis", "Budgeting", "Audit", "Bookkeeping", "SAP", "Taxation",
                "Human Resources", "Recruitment", "Logistics", "Supply Chain", "AutoCAD", "SolidWorks"]


def mock_extract(cv_text):
    skills = [s for s in KNOWN_SKILLS if re.search(rf"\b{re.escape(s)}\b", cv_text, re.I)]
    email = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", cv_text)
    phone = re.search(r"\+?\d[\d ]{8,}\d", cv_text)
    name = cv_text.strip().splitlines()[0].strip()
    return json.dumps({"full_name": name, "email": email.group(0) if email else "",
                       "phone": phone.group(0) if phone else "", "city": "Casablanca",
                       "education": ["Computer Science student"], "skills": skills,
                       "languages": ["English", "French"], "experience": [], "projects": []})


def extract_profile(cv_text, mock=False):
    prompt = PROMPT_EXTRACT.replace("{cv_text}", cv_text)
    keys = ["full_name", "email", "phone", "city", "education", "skills", "languages", "experience", "projects"]
    profile = llm_json(prompt, keys, (lambda: mock_extract(cv_text)) if mock else None)
    # deterministic validation: every extracted skill must literally appear in the CV text
    profile["skills"] = [s for s in profile["skills"] if s.lower() in cv_text.lower()]
    return profile


# ----------------------------------------------------------------------------------------------
# Step 3 - load + filter offers 
# ----------------------------------------------------------------------------------------------
def load_offers(path):
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    needed = {"id", "title", "company", "city", "description", "skills", "deadline", "apply_url"}
    if not rows:
        sys.exit(f"{path} has no offers in it (only the header line, or empty). "
                 "Add offers to it, or use offers.csv (8 sample offers) to test.")
    if not needed.issubset(rows[0].keys()):
        sys.exit(f"offers CSV must contain columns: {sorted(needed)}")
    return rows


def offer_skills(o):
    return [s.strip() for s in o["skills"].split(";") if s.strip()]


def skill_overlap(profile, o):
    """Skills shared by the candidate and the offer.
    Uses the offer's skill list; if it has none, looks for the candidate's skills in title + description."""
    mine = {s.lower() for s in profile["skills"]}
    listed = offer_skills(o)
    if listed:
        return [s for s in listed if s.lower() in mine]
    text = f"{o['title']} {o['description']}".lower()
    return [s for s in profile["skills"] if re.search(rf"(?<!\w){re.escape(s.lower())}(?!\w)", text)]


def prefilter(offers, profile, city=None, top=5, today=None, strict=False):
    today = today or date.today()
    seen, kept, rejected, weak = set(), [], [], []
    for o in offers:
        key = (o["title"].lower(), o["company"].lower())
        if key in seen:
            rejected.append((o["id"], "duplicate")); continue
        seen.add(key)
        if o["deadline"].strip():            # blank = unknown deadline -> keep the offer
            try:
                if datetime.strptime(o["deadline"], "%Y-%m-%d").date() < today:
                    rejected.append((o["id"], "deadline passed")); continue
            except ValueError:
                rejected.append((o["id"], "invalid deadline")); continue
        if city and o["city"].lower() not in (city.lower(), "remote"):
            rejected.append((o["id"], f"city {o['city']}")); continue
        overlap = skill_overlap(profile, o)
        if not overlap:
            weak.append(o); continue
        o = dict(o, _overlap=len(overlap))
        kept.append(o)
    kept.sort(key=lambda x: -x["_overlap"])
    # Real offers often name no exact tool (or use another language), so zero keyword overlap does not mean
    # "bad match". Unless --strict, such offers fill the free slots and the AI score decides.
    if not strict:
        while weak and len(kept) < top:
            kept.append(dict(weak.pop(0), _overlap=0))
    rejected += [(o["id"], "no skill overlap") for o in weak]
    return kept[:top], rejected


# ----------------------------------------------------------------------------------------------
# Step 4 - score with GenAI, then verify with code
# ----------------------------------------------------------------------------------------------
def offer_text(o):
    return (f"Title: {o['title']}\nCompany: {o['company']}\nCity: {o['city']}\n"
            f"Required skills: {o['skills']}\nDescription: {o['description']}")


def score_offer(profile, o, mock=False):
    def mock_fn():
        mine = {s.lower() for s in profile["skills"]}
        req = offer_skills(o)
        m = skill_overlap(profile, o)
        miss = [s for s in req if s.lower() not in mine]
        sc = int(100 * len(m) / max(len(req), len(m), 1))
        return json.dumps({"score": sc, "matching_skills": m, "missing_skills": miss,
                           "reason": f"Matches {len(m)} of {len(req)} required skills."})
    prompt = PROMPT_SCORE.replace("{profile}", json.dumps(profile, ensure_ascii=False)).replace("{offer}", offer_text(o))
    res = llm_json(prompt, ["score", "matching_skills", "missing_skills", "reason"], mock_fn if mock else None)
    res["score"] = max(0, min(100, int(res["score"])))
    # deterministic anti-hallucination check
    mine = {s.lower() for s in profile["skills"]}
    clean = [s for s in res["matching_skills"] if s.lower() in mine]
    if len(clean) != len(res["matching_skills"]):
        res["warning"] = "Model claimed skills not in the CV; they were removed."
        res["matching_skills"] = clean
    return res


# ----------------------------------------------------------------------------------------------
# Step 5 - application pack + form-fill data
# ----------------------------------------------------------------------------------------------
def build_pack(profile, o, mock=False):
    def mock_fn():
        skills = ", ".join(profile["skills"][:4])
        return json.dumps({
            "cover_letter": f"Dear {o['company']} team,\n\nI am applying for the {o['title']} internship. "
                            f"My background includes {skills}, which matches your needs. "
                            f"I would be glad to contribute and learn with your team.\n\nBest regards,\n{profile['full_name']}",
            "answer_motivation": f"I want to apply my skills in {skills} on real projects at {o['company']}.",
            "answer_strengths": f"Hands-on experience with {skills} and a strong will to learn."})
    prompt = PROMPT_PACK.replace("{profile}", json.dumps(profile, ensure_ascii=False)).replace("{offer}", offer_text(o))
    pack = llm_json(prompt, ["cover_letter", "answer_motivation", "answer_strengths"], mock_fn if mock else None)
    # deterministic check: tools mentioned in the letter but absent from the CV
    mine = {s.lower() for s in profile["skills"]}
    text = " ".join(pack.values()).lower()
    suspicious = [s for s in KNOWN_SKILLS if re.search(rf"\b{re.escape(s.lower())}\b", text) and s.lower() not in mine]
    pack["flags"] = [f"mentions '{s}' which is not in the CV" for s in suspicious]
    # deterministic form-fill data (NO AI: copied straight from the validated profile)
    pack["form_fields"] = {"full_name": profile["full_name"], "email": profile["email"],
                           "phone": profile["phone"], "city": profile["city"],
                           "education": "; ".join(profile["education"]),
                           "skills": ", ".join(profile["skills"]),
                           "languages": ", ".join(profile["languages"]),
                           "motivation": pack["answer_motivation"], "strengths": pack["answer_strengths"],
                           "cover_letter": pack["cover_letter"], "apply_url": o["apply_url"]}
    return pack


# ----------------------------------------------------------------------------------------------
# Step 6 - human in the loop + export
# ----------------------------------------------------------------------------------------------
def human_review(o, sc, pack, auto):
    print("\n" + "=" * 70)
    print(f"{o['title']} @ {o['company']} ({o['city']})  score={sc['score']}")
    print(f"Why: {sc['reason']}")
    if sc.get("warning"): print("WARNING:", sc["warning"])
    for f in pack["flags"]: print("FLAG:", f)
    print("-" * 70 + "\n" + pack["cover_letter"])
    if auto:
        return not pack["flags"]          # auto mode only approves clean packs (testing only)
    return input("\nApprove this application? [y/N] ").strip().lower() == "y"


def export(out_dir, rows, approved_packs):
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    with open(out / "ranking.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["id", "title", "company", "score", "matching", "missing", "approved", "apply_url"])
        for r in rows: w.writerow(r)
    for oid, pack in approved_packs.items():
        (out / f"offer_{oid}_cover_letter.txt").write_text(pack["cover_letter"], encoding="utf-8")
        (out / f"offer_{oid}_form_fields.json").write_text(
            json.dumps(pack["form_fields"], indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nExported to {out}/  ({len(approved_packs)} approved application(s))")


CV_EXTENSIONS = {".pdf", ".docx", ".txt"}


def list_cvs(path):
    """A single CV file, or every .pdf/.docx/.txt inside a folder (sorted by name)."""
    p = Path(path)
    if p.is_dir():
        files = sorted(f for f in p.iterdir() if f.is_file() and f.suffix.lower() in CV_EXTENSIONS)
        if not files:
            sys.exit(f"No CV files (.pdf, .docx, .txt) found in folder: {path}")
        return files, True
    if not p.exists():
        sys.exit(f"CV not found: {path}")
    return [p], False


def process_cv(cv_path, offers, a, out_dir, today):
    """Full pipeline for one CV. Returns a summary dict."""
    cv_text = read_cv(str(cv_path))
    profile = extract_profile(cv_text, a.mock)
    print(f"Profile: {profile['full_name']} | skills: {', '.join(profile['skills'])}")

    shortlist, rejected = prefilter(offers, profile, a.city, a.top, today, a.strict)
    print(f"{len(offers)} offers -> {len(shortlist)} shortlisted, {len(rejected)} rejected: {rejected}")
    summary = {"cv": Path(cv_path).name, "name": profile["full_name"], "shortlisted": len(shortlist),
               "approved": 0, "best_offer": "", "best_score": "", "status": "ok"}
    if not shortlist:
        summary["status"] = "no matching offers"
        return summary

    scored = [(o, score_offer(profile, o, a.mock)) for o in shortlist]
    scored.sort(key=lambda x: -x[1]["score"])
    summary["best_offer"] = f"{scored[0][0]['title']} @ {scored[0][0]['company']}"
    summary["best_score"] = scored[0][1]["score"]

    rows, approved = [], {}
    for o, sc in scored:
        pack = build_pack(profile, o, a.mock)
        ok = human_review(o, sc, pack, a.auto_approve)
        if ok: approved[o["id"]] = pack
        rows.append([o["id"], o["title"], o["company"], sc["score"], ";".join(sc["matching_skills"]),
                     ";".join(sc["missing_skills"]), ok, o["apply_url"]])
    export(out_dir, rows, approved)
    summary["approved"] = len(approved)
    return summary


def main():
    ap = argparse.ArgumentParser(description="Internship application assistant")
    ap.add_argument("--cv", required=True, help="a CV file (.pdf/.docx/.txt) OR a folder containing several CVs")
    ap.add_argument("--offers", required=True)
    ap.add_argument("--city"); ap.add_argument("--top", type=int, default=3)
    ap.add_argument("--out", default="output"); ap.add_argument("--mock", action="store_true",
                    help="offline test mode (no API call)")
    ap.add_argument("--auto-approve", action="store_true", help="skip prompts (testing only)")
    ap.add_argument("--today", help="override today's date YYYY-MM-DD (testing)")
    ap.add_argument("--strict", action="store_true", help="drop offers with no keyword overlap with the CV")
    a = ap.parse_args()

    if not a.mock and not os.environ.get("GEMINI_API_KEY", "").strip():
        sys.exit("GEMINI_API_KEY is not set. Set it, or run with --mock to test offline.")

    cvs, batch = list_cvs(a.cv)
    offers = load_offers(a.offers)
    today = datetime.strptime(a.today, "%Y-%m-%d").date() if a.today else None

    summaries = []
    for i, cv in enumerate(cvs, 1):
        if batch:
            print("\n" + "#" * 70 + f"\nCV {i}/{len(cvs)}: {cv.name}\n" + "#" * 70)
        out_dir = Path(a.out) / cv.stem if batch else a.out
        try:
            summaries.append(process_cv(cv, offers, a, out_dir, today))
        except (SystemExit, Exception) as e:      # one bad CV must not stop the others
            msg = str(e) if str(e) else type(e).__name__
            print(f"SKIPPED {cv.name}: {msg}")
            summaries.append({"cv": cv.name, "name": "", "shortlisted": 0, "approved": 0,
                              "best_offer": "", "best_score": "", "status": f"error: {msg}"})
            if not batch:
                sys.exit(msg)

    if batch:
        Path(a.out).mkdir(parents=True, exist_ok=True)
        with open(Path(a.out) / "summary.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(summaries[0].keys())); w.writeheader(); w.writerows(summaries)
        print("\n" + "=" * 70 + "\nSUMMARY")
        for s_ in summaries:
            print(f"- {s_['cv']}: {s_['status']}, shortlisted={s_['shortlisted']}, approved={s_['approved']}, "
                  f"best={s_['best_offer'] or '-'} ({s_['best_score']})")
        print(f"\nPer-CV results are in {a.out}/<cv name>/ and the overview is in {a.out}/summary.csv")


if __name__ == "__main__":
    main()
