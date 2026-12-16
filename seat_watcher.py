#!/usr/bin/env python3
"""Opens a GitHub issue that tags you when a seat opens in a watched UMD section.

GitHub Actions runs this on a schedule (.github/workflows/seat-watcher.yml).
An open issue means the seat is open now. It closes itself once the section fills.

To print the current seats on your own computer: python3 seat_watcher.py --once
"""
import json
import os
import sys
import time
import urllib.request
from html.parser import HTMLParser

# ---------- what to watch ----------
TERM = "202701"  # Spring 2027
WATCH = {
    "CMSC351": "Ting Jiang",
    "CMSC330": "Anwar Mamat",
    "STAT401": "Archana Khurana",
}
CHECKS_PER_RUN = 4        # checks each time GitHub starts the job
SECONDS_BETWEEN = 60
# -----------------------------------

URL = "https://app.testudo.umd.edu/soc/{term}/sections?courseIds={course}"
BOT = "github-actions[bot]"


class SectionParser(HTMLParser):
    """Collects section id, instructors, open seats and waitlist for each section."""
    FIELDS = {
        "section-id": "id",
        "section-instructor": "instructor",
        "open-seats-count": "open",
        "waitlist-count": "waitlist",
    }

    def __init__(self):
        super().__init__()
        self.sections = []
        self.field = None
        self.tag = None
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        if self.field:
            if tag == self.tag:
                self.depth += 1
            return
        for cls in (dict(attrs).get("class") or "").split():
            if cls not in self.FIELDS:
                continue
            field = self.FIELDS[cls]
            if field == "id":
                self.sections.append({"id": "", "instructor": "", "open": "", "waitlist": ""})
            if self.sections:
                self.field, self.tag, self.depth = field, tag, 1
            return

    def handle_endtag(self, tag):
        if self.field and tag == self.tag:
            self.depth -= 1
            if self.depth == 0:
                self.sections[-1][self.field] += " "
                self.field = None

    def handle_data(self, data):
        if self.field:
            self.sections[-1][self.field] += data


def to_int(text):
    digits = "".join(c for c in text if c.isdigit())
    return int(digits) if digits else None


def parse(html):
    parser = SectionParser()
    parser.feed(html)
    return [
        {
            "id": s["id"].strip(),
            "instructor": " ".join(s["instructor"].split()),
            "open": to_int(s["open"]),
            "waitlist": to_int(s["waitlist"]),
        }
        for s in parser.sections
    ]


def fetch(course):
    request = urllib.request.Request(
        URL.format(term=TERM, course=course),
        headers={"User-Agent": "Mozilla/5.0 (personal seat watcher)"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8", "replace")


def check(course, instructor):
    """Watched sections for one course. Raises if the page can't be read properly."""
    wanted = instructor.lower()
    found = [s for s in parse(fetch(course)) if wanted in s["instructor"].lower()]
    if not found:
        raise RuntimeError(f"no {course} sections found for {instructor}")
    if any(s["open"] is None for s in found):
        raise RuntimeError(f"couldn't read the seat counts for {course}")
    return found


def github(method, path, data=None):
    request = urllib.request.Request(
        f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}{path}",
        method=method,
        data=json.dumps(data).encode() if data is not None else None,
        headers={
            "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def open_issue(issues, title, body):
    owner = os.environ["GITHUB_REPOSITORY_OWNER"]
    issue = github("POST", "/issues", {"title": title, "body": f"@{owner} {body}"})
    issues[title] = issue["number"]
    log(f"ALERT: {title}")


def close_issue(issues, title):
    github("PATCH", f"/issues/{issues[title]}", {"state": "closed"})
    del issues[title]
    log(f"closed: {title}")


def seat_title(course, section_id, instructor):
    return f"SEAT OPEN: {course} {section_id} ({instructor})"


def error_title(course):
    return f"Seat watcher can't check {course}"


def log(text):
    print(time.strftime("%H:%M:%S"), text, flush=True)


def check_all(issues, errors):
    """One pass over every course. Returns nothing; updates issues and errors."""
    for course, instructor in WATCH.items():
        try:
            sections = check(course, instructor)
        except Exception as error:
            errors.setdefault(course, []).append(str(error))
            log(f"{course}: check failed ({error})")
            continue
        log(f"{course}: " + ", ".join(f"{s['id']}={s['open']}" for s in sections))
        try:
            for s in sections:
                title = seat_title(course, s["id"], instructor)
                if s["open"] > 0 and title not in issues:
                    waiting = f" {s['waitlist']} on the waitlist." if s["waitlist"] else ""
                    open_issue(issues, title,
                               f"{course} section {s['id']} with {instructor} has "
                               f"{s['open']} open.{waiting}\n\n"
                               "Register: https://app.testudo.umd.edu")
                elif s["open"] == 0 and title in issues:
                    close_issue(issues, title)
            if error_title(course) in issues:
                close_issue(issues, error_title(course))
        except Exception as error:
            log(f"{course}: GitHub issue update failed, will retry ({error})")


def main():
    if "--once" in sys.argv:
        for course, instructor in WATCH.items():
            for s in check(course, instructor):
                print(f"{course} {s['id']}  {s['instructor']}: {s['open']} open")
        return

    if os.environ.get("SEND_TEST") == "true":
        open_issue({}, "Seat watcher test",
                   "it works. You'll get one like this when a seat opens. "
                   "You can close this issue.")

    # Only trust issues this watcher made, since anyone can post on a public repo.
    issues = {
        i["title"]: i["number"]
        for i in github("GET", "/issues?state=open&per_page=100")
        if i["user"]["login"] == BOT
    }
    errors = {}
    for n in range(CHECKS_PER_RUN):
        if n:
            time.sleep(SECONDS_BETWEEN)
        check_all(issues, errors)

    # Report a course only if every check in this run failed.
    for course, messages in errors.items():
        if len(messages) == CHECKS_PER_RUN and error_title(course) not in issues:
            open_issue(issues, error_title(course),
                       f"every check failed this run, so seats in {course} aren't being "
                       f"watched right now. Last error: {messages[-1]}\n\n"
                       "This closes itself when checks work again.")


if __name__ == "__main__":
    main()
