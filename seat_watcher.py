#!/usr/bin/env python3
"""Emails you when a seat opens in a watched UMD section. macOS, no installs needed.

  python3 seat_watcher.py --setup    save your email + Gmail app password, send a test
  python3 seat_watcher.py --once     print current seats, send nothing
  caffeinate -i python3 seat_watcher.py    watch until you press Control-C
"""
import json
import os
import random
import smtplib
import ssl
import subprocess
import sys
import time
import urllib.request
from email.message import EmailMessage
from html.parser import HTMLParser
from pathlib import Path

# ---------- what to watch ----------
TERM = "202701"  # Spring 2027
WATCH = {
    "CMSC351": "Ting Jiang",
    "CMSC330": "Anwar Mamat",
    "STAT401": "Archana Khurana",
}
CHECK_EVERY = 120        # seconds between checks
WARN_AFTER_FAILS = 15    # failed checks in a row before emailing you (~30 min)
# -----------------------------------

URL = "https://app.testudo.umd.edu/soc/{term}/sections?courseIds={course}"
CONFIG = Path.home() / ".seat_watcher.json"
KEYCHAIN = "umd-seat-watcher"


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


def tls():
    context = ssl.create_default_context()
    # Some Mac Python installs ship without certificates; use the system's.
    if not context.cert_store_stats()["x509_ca"] and os.path.exists("/etc/ssl/cert.pem"):
        context.load_verify_locations("/etc/ssl/cert.pem")
    return context


def fetch(course):
    request = urllib.request.Request(
        URL.format(term=TERM, course=course),
        headers={"User-Agent": "Mozilla/5.0 (personal seat watcher)"},
    )
    with urllib.request.urlopen(request, timeout=30, context=tls()) as response:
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


def send_email(config, subject, body):
    password = subprocess.run(
        ["security", "find-generic-password", "-s", KEYCHAIN, "-a", config["from"], "-w"],
        capture_output=True, text=True, check=True,
    ).stdout.strip().replace(" ", "")
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = config["from"], config["to"], subject
    message.set_content(body)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30, context=tls()) as server:
        server.login(config["from"], password)
        server.send_message(message)


def setup():
    sender = input("Gmail address to send from: ").strip()
    to = input(f"Email address to alert [{sender}]: ").strip() or sender
    print("Paste your 16-character Gmail app password when asked (nothing shows as you type).")
    subprocess.run(
        ["security", "add-generic-password", "-U", "-s", KEYCHAIN, "-a", sender, "-w"],
        check=True,
    )
    config = {"from": sender, "to": to}
    send_email(config, "Seat watcher test", "It works. You'll get an email like this when a seat opens.")
    CONFIG.write_text(json.dumps(config))
    print(f"Test email sent to {to}.")


def log(text):
    print(time.strftime("%b %d %H:%M:%S"), text, flush=True)


def run_check(config, was_open, fails):
    """One pass over all courses. Emails only when a section goes from full to open."""
    for course, instructor in WATCH.items():
        try:
            sections = check(course, instructor)
        except Exception as error:
            fails[course] = fails.get(course, 0) + 1
            log(f"{course}: check failed ({error})")
            if fails[course] == WARN_AFTER_FAILS:
                try:
                    send_email(config, f"Seat watcher can't check {course}",
                               f"{fails[course]} checks in a row failed. Last error: {error}")
                except Exception as mail_error:
                    log(f"couldn't send warning email ({mail_error})")
            continue
        fails[course] = 0
        log(f"{course}: " + ", ".join(f"{s['id']}={s['open']}" for s in sections))

        open_now = [s for s in sections if s["open"] > 0]
        new = [s for s in open_now if (course, s["id"]) not in was_open]
        if new:
            subject = f"SEAT OPEN: {course} " + ", ".join(f"{s['id']} ({s['open']})" for s in new)
            lines = [f"{course} with {instructor}", ""]
            for s in new:
                note = f", {s['waitlist']} on waitlist" if s["waitlist"] else ""
                lines.append(f"Section {s['id']}: {s['open']} open{note}")
            lines += ["", "Register: https://app.testudo.umd.edu"]
            try:
                send_email(config, subject, "\n".join(lines))
                log("EMAILED: " + subject)
            except Exception as error:
                log(f"SEAT OPEN but email failed, will retry ({error}): {subject}")
                continue  # not marked as alerted, so the next check tries again
        was_open.difference_update({key for key in was_open if key[0] == course})
        was_open.update((course, s["id"]) for s in open_now)


def main():
    if "--setup" in sys.argv:
        return setup()
    if "--once" in sys.argv:
        for course, instructor in WATCH.items():
            for s in check(course, instructor):
                print(f"{course} {s['id']}  {s['instructor']}: {s['open']} open")
        return
    if not CONFIG.exists():
        sys.exit("Run this first: python3 seat_watcher.py --setup")
    config = json.loads(CONFIG.read_text())
    was_open, fails = set(), {}
    log(f"Watching. Alerts go to {config['to']}. Press Control-C to stop.")
    while True:
        run_check(config, was_open, fails)
        time.sleep(CHECK_EVERY + random.uniform(0, 15))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
