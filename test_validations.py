"""Tests for the deterministic safety nets (no API needed). Run: python test_validations.py"""
import json, internship_assistant as ia

profile = {"full_name": "Sara", "email": "s@x.com", "phone": "1", "city": "Casablanca",
           "education": [], "skills": ["Python", "SQL"], "languages": [], "experience": [], "projects": []}
offer = {"id": "9", "title": "T", "company": "C", "city": "Casablanca", "description": "d",
         "skills": "Python;Docker", "deadline": "2027-01-01", "apply_url": "u"}

def test_hallucinated_skill_removed():
    bad = json.dumps({"score": 90, "matching_skills": ["Python", "Docker"], "missing_skills": [], "reason": "x"})
    ia.call_llm = lambda p, m=None, max_tokens=1500: bad
    res = ia.score_offer(profile, offer)
    assert res["matching_skills"] == ["Python"] and "warning" in res

def test_invalid_json_retries_then_fails():
    ia.call_llm = lambda p, m=None, max_tokens=1500: "not json at all"
    try:
        ia.score_offer(profile, offer); assert False
    except RuntimeError: pass

def test_fenced_json_is_accepted():
    ok = "```json\n" + json.dumps({"score": 150, "matching_skills": [], "missing_skills": [], "reason": "x"}) + "\n```"
    ia.call_llm = lambda p, m=None, max_tokens=1500: ok
    assert ia.score_offer(profile, offer)["score"] == 100      # clamped to 0-100

def test_letter_mentioning_unknown_tool_is_flagged():
    pack = json.dumps({"cover_letter": "I master Docker and Python.", "answer_motivation": "m", "answer_strengths": "s"})
    ia.call_llm = lambda p, m=None, max_tokens=1500: pack
    assert any("Docker" in f for f in ia.build_pack(profile, offer)["flags"])

if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"): fn(); print("PASS", name)
