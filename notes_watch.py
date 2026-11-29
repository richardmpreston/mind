#!/usr/bin/python3
"""Send new notes from the Notes folder "Mind" to the mind endpoint.

Runs on the MAC MINI under launchd (com.richardpreston.mindnotes, every 5 minutes).
Stdlib only, system python. Reads Notes through JXA, posts each unseen note the
way the Shortcut's text branch does: {"text": ...} plus {"url": ...} when the
note holds a link, so the endpoint catalogues and embeds it like any capture.

  ~/.mind_secret            MIND_SECRET, one line. Never in this public repo.
  ~/.mind_notes_seen.json   ids already sent. If it is MISSING, the first run
                            marks every note now in the folder as seen and sends
                            nothing - that is the seed, so notes imported by hand
                            before the watcher existed are not saved twice.

One-way: a note edited after it was sent is not re-sent. Images and other
attachments are not sent; a note with neither text nor a link is skipped.

  notes_watch.py            the launchd run
  notes_watch.py --dry      show what would be sent, send nothing, record nothing
  notes_watch.py --selftest
"""
import json, os, re, subprocess, sys, urllib.request
from datetime import datetime

ENDPOINT = "https://bxfyqkqwyyqfxsibywtg.supabase.co/functions/v1/mind"
FOLDER = "Mind"
SECRET = os.path.expanduser("~/.mind_secret")
SEEN = os.path.expanduser("~/.mind_notes_seen.json")

JXA = """
const f = Application('Notes').folders.whose({name: '%s'})();
JSON.stringify(f.length ? f[0].notes().map(n => ({id: n.id(), name: n.name(),
  plaintext: n.plaintext(), body: n.body()})) : null);
""" % FOLDER


def payload(note):
    """The request body for one note, or None when there is nothing to send."""
    text = note["plaintext"].replace("￼", "").strip()   # U+FFFC = an attachment
    links = re.findall(r'href="?(https?://[^"\s>]+)', note["body"])
    if links:
        return {"url": links[0], "text": text}  # text beside a URL is the "highlight"
    return {"text": text} if text else None


def log(*a):
    print(datetime.now().strftime("%Y-%m-%d %H:%M"), *a, flush=True)


def main(dry):
    try:
        out = subprocess.run(["osascript", "-l", "JavaScript", "-e", JXA],
                             capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:   # Notes is waiting on a dialog on the Mini's screen
        sys.exit(log("Notes did not answer in 60s - look at the Mini's screen"))
    if out.returncode:
        sys.exit(log("osascript failed:", out.stderr.strip()))
    notes = json.loads(out.stdout)
    if notes is None:
        sys.exit(log(f'no Notes folder named "{FOLDER}"'))

    if not os.path.exists(SEEN):
        if not dry:
            json.dump([n["id"] for n in notes], open(SEEN, "w"))
        return log(f"seed: {len(notes)} existing note(s) marked as seen, none sent")

    seen = set(json.load(open(SEEN)))
    secret = None if dry else open(SECRET).read().strip()
    for n in notes:
        if n["id"] in seen:
            continue
        body = payload(n)
        if dry:
            print(n["name"], "->", body)
            continue
        if body:
            req = urllib.request.Request(ENDPOINT, json.dumps(body).encode(), method="POST",
                headers={"content-type": "application/json", "x-mind-secret": secret})
            try:
                with urllib.request.urlopen(req, timeout=90) as r:
                    log("saved:", n["name"], r.status)
            except Exception as e:   # left unseen, so the next run retries it
                log("FAILED:", n["name"], e)
                continue
        else:
            log("skipped, no text or link:", n["name"])
        seen.add(n["id"])
        json.dump(sorted(seen), open(SEEN, "w"))


def selftest():
    link = {"plaintext": "Why is wales so poor\n￼\n",
            "body": '<h1>Why is wales so poor</h1><div><a href=https://www.instagram.com/reel/X/?a=b==>x</a></div>'}
    assert payload(link) == {"url": "https://www.instagram.com/reel/X/?a=b==", "text": "Why is wales so poor"}, payload(link)
    quoted = {"plaintext": "t", "body": '<a href="https://e.com/p">e</a>'}
    assert payload(quoted)["url"] == "https://e.com/p"
    assert payload({"plaintext": "Just a thought", "body": "<div>Just a thought</div>"}) == {"text": "Just a thought"}
    assert payload({"plaintext": "￼", "body": "<img>"}) is None
    print("selftest ok")


if __name__ == "__main__":
    selftest() if "--selftest" in sys.argv else main("--dry" in sys.argv)
