# Seat Watcher

Checks UMD's Schedule of Classes and opens an issue that tags the repo owner when a
watched section has a seat. GitHub then emails the owner. No passwords needed.

- **Change what's watched:** edit `TERM` and `WATCH` at the top of `seat_watcher.py`.
- **Send a test alert:** Actions → Seat watcher → Run workflow, and tick "Send me a test alert".
- **Stop it:** Actions → Seat watcher → ••• → Disable workflow.
