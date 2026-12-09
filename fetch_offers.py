#!/usr/bin/env python3
"""
fetch_offers.py - collect internship offers from public web pages into offers.csv

How it works (polite scraping, standard library only):
  1. Reads a list of URLs (urls.txt): career pages, listing pages or single offer pages.
  2. For every URL it first checks robots.txt and SKIPS pages the site forbids to bots.
  3. Waits between requests (default 3 s), identifies itself with a clear User-Agent.
  4. Extracts offers from the schema.org "JobPosting" JSON-LD that many sites publish for Google.
     If a page has none, it follows up to --max-links offer-looking links on the same domain.
  5. Keeps only internships (keyword filter), de-duplicates by URL, writes/append to offers.csv.

Not supported on purpose: login-protected sites (LinkedIn, etc.), CAPTCHAs, or anything that
robots.txt or the site's terms forbid. Always check a site's terms before scraping it.

Usage:
    python fetch_offers.py --urls urls.txt --out offers.csv --append
"""
import argparse
import csv
import html
import json
import re
import time
import urllib.request
import urllib.robotparser
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlparse

USER_AGENT = "InternshipAssistantBot/1.0 (student project; polite, respects robots.txt)"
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
INTERN_RE = re.compile(r"\b(intern|internship|stage|stagiaire|pfe|trainee)\b", re.I)
LINK_RE = re.compile(r"(stage|intern|offer|offre|job|emploi|career|carriere|recrut)", re.I)
FIELDS = ["id", "title", "company", "city", "description", "skills", "deadline", "apply_url"]

_robots_cache = {}


def allowed_by_robots(url: str) -> bool:
    """True only if robots.txt allows our user agent to fetch this URL."""
    p = urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    if base not in _robots_cache:
        rp = urllib.robotparser.RobotFileParser()
        try:
            req = urllib.request.Request(base + "/robots.txt", headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=15) as r:
                rp.parse(r.read().decode("utf-8", "ignore").splitlines())
        except Exception:
            rp = None            # robots.txt unreachable -> we allow, but stay slow and polite
        _robots_cache[base] = rp
    rp = _robots_cache[base]
    return True if rp is None else rp.can_fetch(USER_AGENT, url)


def fetch(url: str, delay: float) -> str:
    time.sleep(delay)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "en,fr;q=0.8"})
    with urllib.request.urlopen(req, timeout=20) as r:
        if "html" not in r.headers.get("Content-Type", "html"):
            return ""
        return r.read(2_000_000).decode(r.headers.get_content_charset() or "utf-8", "ignore")


def clean(text) -> str:
    text = re.sub(r"(?i)<\s*/?\s*(br|p|li|div|ul|ol|h[1-6])\b[^>]*>", " ", str(text or ""))  # block tags -> space
    text = re.sub(r"<[^>]+>", "", text)                                                  # inline tags -> nothing
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def json_ld_blocks(page: str):
    for m in re.finditer(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            yield json.loads(m.group(1).strip())
        except json.JSONDecodeError:
            continue


def walk(node):
    """Yield every dict found in nested JSON (handles @graph and lists)."""
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from walk(v)


def to_offer(jp: dict, page_url: str):
    title = clean(jp.get("title"))
    if not title:
        return None
    org = jp.get("hiringOrganization") or {}
    company = clean(org.get("name") if isinstance(org, dict) else org)
    loc = jp.get("jobLocation")
    if isinstance(loc, list) and loc:
        loc = loc[0]
    addr = (loc or {}).get("address", {}) if isinstance(loc, dict) else {}
    city = clean(addr.get("addressLocality") if isinstance(addr, dict) else addr)
    if jp.get("jobLocationType") == "TELECOMMUTE" and not city:
        city = "Remote"
    desc = clean(jp.get("description"))
    declared = jp.get("skills")
    declared = [clean(s) for s in declared] if isinstance(declared, list) else \
        [clean(s) for s in re.split(r"[;,]", declared)] if declared else []
    detected = [s for s in KNOWN_SKILLS if re.search(rf"(?<!\w){re.escape(s)}(?!\w)", f"{title} {desc}", re.I)]
    skills = list(dict.fromkeys([s for s in declared if s] + detected))
    deadline = clean(jp.get("validThrough"))[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", deadline):
        deadline = ""            # unknown: the assistant keeps offers without a deadline
    url = clean(jp.get("url")) or page_url
    return {"title": title, "company": company, "city": city, "description": desc[:1500],
            "skills": ";".join(skills), "deadline": deadline, "apply_url": urljoin(page_url, url)}


def extract_offers(page: str, page_url: str):
    offers = []
    for block in json_ld_blocks(page):
        for node in walk(block):
            t = node.get("@type")
            if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
                o = to_offer(node, page_url)
                if o:
                    offers.append(o)
    return offers


def candidate_links(page: str, page_url: str, limit: int):
    host = urlparse(page_url).netloc
    seen, out = set(), []
    for href in re.findall(r'<a[^>]+href=["\']([^"\'#]+)["\']', page, re.I):
        u = urljoin(page_url, html.unescape(href))
        if urlparse(u).netloc == host and u != page_url and LINK_RE.search(u) and u not in seen:
            seen.add(u); out.append(u)
        if len(out) >= limit:
            break
    return out


def collect(urls, delay, max_links, keyword_re):
    found, report = [], []
    for url in urls:
        if not allowed_by_robots(url):
            report.append((url, "SKIPPED: robots.txt disallows")); continue
        try:
            page = fetch(url, delay)
        except Exception as e:
            report.append((url, f"ERROR: {e}")); continue
        offers = extract_offers(page, url)
        if not offers and max_links:
            for link in candidate_links(page, url, max_links):
                if not allowed_by_robots(link):
                    continue
                try:
                    offers += extract_offers(fetch(link, delay), link)
                except Exception:
                    continue
        kept = [o for o in offers if keyword_re.search(o["title"])]
        report.append((url, f"{len(offers)} offer(s) found, {len(kept)} match the keyword filter"))
        found += kept
    return found, report


def write_csv(offers, out: str, append: bool):
    path = Path(out)
    existing = []
    if append and path.exists():
        with open(path, newline="", encoding="utf-8") as f:
            existing = list(csv.DictReader(f))
    known_urls = {r["apply_url"] for r in existing}
    next_id = max([int(r["id"]) for r in existing if str(r["id"]).isdigit()] + [0]) + 1
    added = 0
    for o in offers:
        if o["apply_url"] in known_urls:
            continue
        known_urls.add(o["apply_url"]); existing.append({"id": next_id, **o}); next_id += 1; added += 1
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS); w.writeheader(); w.writerows(existing)
    return added, len(existing)


def main():
    ap = argparse.ArgumentParser(description="Polite offer collector (robots.txt aware)")
    ap.add_argument("--urls", required=True, help="text file, one URL per line (# for comments)")
    ap.add_argument("--out", default="offers.csv")
    ap.add_argument("--append", action="store_true", help="keep existing rows in the CSV")
    ap.add_argument("--delay", type=float, default=3.0, help="seconds between requests")
    ap.add_argument("--max-links", type=int, default=10, help="offer links to follow per listing page (0 = none)")
    ap.add_argument("--keyword", default=INTERN_RE.pattern, help="regex the offer title must match")
    a = ap.parse_args()
    urls = [l.strip() for l in Path(a.urls).read_text(encoding="utf-8").splitlines()
            if l.strip() and not l.startswith("#")]
    offers, report = collect(urls, a.delay, a.max_links, re.compile(a.keyword, re.I))
    for url, msg in report:
        print(f"- {url}\n    {msg}")
    added, total = write_csv(offers, a.out, a.append)
    print(f"\n{added} new offer(s) written to {a.out} ({total} total).")
    if not added:
        print("Nothing new. The sites may not publish JobPosting data, may forbid bots, or have no matching offers.")


if __name__ == "__main__":
    main()
