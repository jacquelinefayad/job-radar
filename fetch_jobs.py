"""Daily job radar: pulls public Greenhouse, Lever and Ashby feeds for target companies,
filters by title and location, and records only jobs not seen before.

Outputs (in data/):
  seen.json            ids of every job already recorded
  ats_map.json         which job system each company uses (auto-detected)
  new/YYYY-MM-DD.json  today's new matching jobs
  latest.md            human-readable list of today's new jobs
  unresolved.txt       companies whose feed could not be found (fix their slug)
"""
import csv
import datetime as dt
import html
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parent
DATA = ROOT / "data"
CONFIG = json.loads((ROOT / "config.json").read_text())
UA = {"User-Agent": "job-radar/1.0 (personal job search)"}

FEEDS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{slug}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true",
}


def get_json(url):
    req = urllib.request.Request(url, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return None


def load(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def strip_html(text):
    return re.sub(r"<[^>]+>", " ", html.unescape(text or ""))


SALARY_RE = re.compile(r"\$\s?(\d{2,3})(?:,(\d{3})|\s?[kK])")


def salary_range(text):
    vals = []
    for m in SALARY_RE.finditer(text or ""):
        n = int(m.group(1)) * 1000
        if 40000 <= n <= 900000:
            vals.append(n)
    return (min(vals), max(vals)) if vals else (None, None)


def normalize(ats, company, raw):
    """Turn one feed's job list into common records."""
    jobs = []
    if ats == "greenhouse":
        for j in raw.get("jobs", []):
            text = strip_html(j.get("content"))
            lo, hi = salary_range(text)
            jobs.append({
                "id": f"gh-{company}-{j['id']}", "company": company, "title": j.get("title", ""),
                "location": (j.get("location") or {}).get("name", ""),
                "url": j.get("absolute_url", ""),
                "posted": j.get("first_published") or j.get("updated_at", ""),
                "pay_low": lo, "pay_high": hi, "description": text[:6000],
            })
    elif ats == "lever":
        for j in raw:
            cats = j.get("categories") or {}
            text = (j.get("descriptionPlain") or "") + " " + " ".join(
                strip_html(l.get("content")) for l in j.get("lists", []))
            sr = j.get("salaryRange") or {}
            lo, hi = (sr.get("min"), sr.get("max")) if sr else salary_range(text)
            loc = cats.get("location", "") or ""
            if j.get("workplaceType") == "remote" and "remote" not in loc.lower():
                loc += " (Remote)"
            created = j.get("createdAt")
            jobs.append({
                "id": f"lv-{company}-{j['id']}", "company": company, "title": j.get("text", ""),
                "location": loc, "url": j.get("hostedUrl", ""),
                "posted": dt.datetime.utcfromtimestamp(created / 1000).isoformat() if created else "",
                "pay_low": lo, "pay_high": hi, "description": text[:6000],
            })
    elif ats == "ashby":
        for j in raw.get("jobs", []):
            if not j.get("isListed", True):
                continue
            text = j.get("descriptionPlain") or strip_html(j.get("descriptionHtml"))
            comp = (j.get("compensation") or {}).get("compensationTierSummary") or ""
            lo, hi = salary_range(comp or text)
            loc = j.get("location", "") or ""
            if j.get("isRemote") and "remote" not in loc.lower():
                loc += " (Remote)"
            jobs.append({
                "id": f"ab-{company}-{j.get('id')}", "company": company, "title": j.get("title", ""),
                "location": loc, "url": j.get("jobUrl", ""), "posted": j.get("publishedAt", ""),
                "pay_low": lo, "pay_high": hi, "description": text[:6000],
            })
    return jobs


YEARS_RE = re.compile(r"(\d{1,2})\s*\+?\s*(?:(?:-|\u2013|to)\s*\d{1,2}\s*\+?\s*)?years?\b(?=.{0,80}experience)", re.I | re.S)


def years_asked(text):
    """Largest minimum-years requirement mentioned near the word 'experience', or None."""
    vals = [int(m.group(1)) for m in YEARS_RE.finditer(text or "")]
    vals = [v for v in vals if 1 <= v <= 15]
    return max(vals) if vals else None


def tier(years):
    if years is None:
        return "Years not stated"
    if years <= 4:
        return "Meets years"
    if years <= 5:
        return "Apply if strong match"
    if years <= 7:
        return "Referral or strong match"
    return "Skip for now"


def matches(job):
    title = " " + job["title"].lower() + " "
    loc = job["location"].lower()
    if not any(k in title for k in CONFIG["title_include"]):
        return False
    if any(k in title for k in CONFIG["title_exclude"]):
        return False
    if not any(k in loc for k in CONFIG["location_include"]):
        return False
    if "remote" in loc and "new york" not in loc and any(k in loc for k in CONFIG["location_exclude_if_remote"]):
        return False
    return True


def main():
    DATA.mkdir(exist_ok=True)
    (DATA / "new").mkdir(exist_ok=True)
    seen = set(load(DATA / "seen.json", []))
    ats_map = load(DATA / "ats_map.json", {})
    first_run = not seen

    companies = list(csv.DictReader((ROOT / "companies.csv").open()))
    new_jobs, unresolved = [], []

    for c in companies:
        slug, name = c["slug"].strip(), c["name"].strip()
        order = [ats_map[slug]] if slug in ats_map else list(FEEDS)
        found = False
        for ats in order:
            raw = get_json(FEEDS[ats].format(slug=slug))
            if raw is None:
                continue
            jobs = normalize(ats, name, raw)
            if ats != "lever" and not raw.get("jobs") and slug not in ats_map:
                continue  # empty board on this system; try the next one
            ats_map[slug] = ats
            found = True
            for job in jobs:
                if job["id"] in seen:
                    continue
                seen.add(job["id"])
                if matches(job):
                    job["ats"] = ats
                    job["years"] = years_asked(job["description"])
                    job["tier"] = tier(job["years"])
                    if job["years"] is not None and job["years"] >= CONFIG.get("max_years", 8):
                        continue
                    new_jobs.append(job)
            break
        if not found:
            unresolved.append(f"{name},{slug}")
        print(f"{name:20s} {ats_map.get(slug, 'NOT FOUND')}", file=sys.stderr)

    today = dt.date.today().isoformat()
    floor = CONFIG["pay_floor_flag"]
    for j in new_jobs:
        j["below_pay_floor"] = bool(j["pay_high"] and j["pay_high"] < floor)
        j["first_run_backlog"] = first_run

    (DATA / "seen.json").write_text(json.dumps(sorted(seen)))
    (DATA / "ats_map.json").write_text(json.dumps(ats_map, indent=2, sort_keys=True))
    (DATA / "unresolved.txt").write_text("\n".join(unresolved) + ("\n" if unresolved else ""))
    (DATA / "new" / f"{today}.json").write_text(json.dumps(new_jobs, indent=2))

    lines = [f"# New matching jobs, {today}", ""]
    if first_run:
        lines += ["First run: this is the full current backlog, not just new postings.", ""]
    lines += [f"{len(new_jobs)} new jobs across {len(companies) - len(unresolved)} companies "
              f"({len(unresolved)} feeds not found).", ""]
    order = {"Meets years": 0, "Apply if strong match": 1, "Years not stated": 2, "Referral or strong match": 3}
    for j in sorted(new_jobs, key=lambda x: (x["below_pay_floor"], order.get(x["tier"], 9), x["company"])):
        pay = f"${j['pay_low']:,}-${j['pay_high']:,}" if j["pay_low"] and j["pay_high"] else "pay not listed"
        flag = " (below pay floor)" if j["below_pay_floor"] else ""
        yrs = f"{j['years']}+ yrs" if j["years"] else "yrs n/a"
        lines.append(f"- **{j['company']}**: [{j['title']}]({j['url']}) | {j['location']} | {pay} | {yrs}, {j['tier']}{flag}")
    (DATA / "latest.md").write_text("\n".join(lines) + "\n")
    print(f"{len(new_jobs)} new matching jobs; {len(unresolved)} unresolved", file=sys.stderr)


if __name__ == "__main__":
    main()
