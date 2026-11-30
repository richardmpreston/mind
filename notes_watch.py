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

One-way: a note edited after it was sent is not re-sent. Pictures: a link
note sends its first pasted picture, or else Notes' own link-preview image,
as the link's headline picture (hero_base64); a note with no link sends its
first pasted picture as an image capture. Other attachments are not sent.
The previews live in Notes' own files, which need Full Disk Access for the Python
app on the Mini (a launchd job gets no prompt; without it the log says so).

  notes_watch.py            the launchd run
  notes_watch.py --dry      show what would be sent, send nothing, record nothing
  notes_watch.py --selftest
"""
import base64, glob, json, os, re, subprocess, sys, urllib.request
from datetime import datetime

ENDPOINT = "https://bxfyqkqwyyqfxsibywtg.supabase.co/functions/v1/mind"
FOLDER = "Mind"
SECRET = os.path.expanduser("~/.mind_secret")
SEEN = os.path.expanduser("~/.mind_notes_seen.json")
NOTES_STORE = os.path.expanduser("~/Library/Group Containers/group.com.apple.notes")
MAX_B64 = 6_500_000   # about 5 MB of picture, Claude's per-image limit

JXA = """
const f = Application('Notes').folders.whose({name: '%s'})();
JSON.stringify(f.length ? f[0].notes().map(n => ({id: n.id(), name: n.name(),
  plaintext: n.plaintext(), body: n.body(),
  attachments: n.attachments().map(a => a.contentIdentifier())})) : null);
""" % FOLDER


def preview(cid):
    """Notes' link-preview picture for an attachment, as base64, or None.
    Stored as Previews/<UUID>-1-<w>x<h>-0.png; the biggest file is the best."""
    uuid = re.sub(r"^cid:|@.*$", "", cid or "")
    try:   # glob hides a refusal as "no files"; macOS refuses without Full Disk Access
        os.listdir(f"{NOTES_STORE}/Accounts")
    except PermissionError:
        log("no access to Notes' files - give python3 Full Disk Access on the Mini; sent without picture")
        return None
    files = glob.glob(f"{NOTES_STORE}/Accounts/*/Previews/{uuid}-*") if uuid else []
    if not files:
        return None
    return base64.b64encode(open(max(files, key=os.path.getsize), "rb").read()).decode()


def payload(note, find_preview=preview):
    """The request body for one note, or None when there is nothing to send."""
    text = note["plaintext"].replace("￼", "").strip()   # U+FFFC = an attachment
    links = re.findall(r'href="?(https?://[^"\s>]+)', note["body"])
    # ponytail: an oversized picture is dropped, not shrunk
    pics = [p for p in re.findall(r'src="data:(image/[\w.+-]+);base64,([^"]+)"', note["body"])
            if len(p[1]) <= MAX_B64]
    if links:
        body = {"url": links[0], "text": text}   # text beside a URL is the "highlight"
        hero = pics[0][1] if pics else next(
            filter(None, map(find_preview, note.get("attachments", []))), None)
        return {**body, "hero_base64": hero} if hero else body
    if pics:
        return {"image_base64": pics[0][1], "media_type": pics[0][0], "text": text}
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
            print(n["name"], "->", {k: v if len(v) < 100 else f"<{len(v)} chars>"
                                    for k, v in (body or {}).items()})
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
    none = lambda cid: None
    assert payload(link, none) == {"url": "https://www.instagram.com/reel/X/?a=b==", "text": "Why is wales so poor"}
    # a link takes Notes' preview picture when the note has no pasted one...
    link["attachments"] = ["cid:ABC@icloud.apple.com"]
    assert payload(link, lambda cid: "PREVIEW" if "ABC" in cid else None)["hero_base64"] == "PREVIEW"
    # ...and a pasted picture wins over the preview
    pic = {**link, "body": link["body"] + '<img style="x" src="data:image/png;base64,PASTED">'}
    assert payload(pic, lambda cid: "PREVIEW")["hero_base64"] == "PASTED"
    # a picture note with no link is an image capture, its text riding along
    only = {"plaintext": "Fig 1\n￼", "body": '<div>Fig 1</div><img src="data:image/jpeg;base64,J">'}
    assert payload(only, none) == {"image_base64": "J", "media_type": "image/jpeg", "text": "Fig 1"}
    quoted = {"plaintext": "t", "body": '<a href="https://e.com/p">e</a>'}
    assert payload(quoted)["url"] == "https://e.com/p"
    assert payload({"plaintext": "Just a thought", "body": "<div>Just a thought</div>"}) == {"text": "Just a thought"}
    assert payload({"plaintext": "￼", "body": "<img>"}) is None
    print("selftest ok")


if __name__ == "__main__":
    selftest() if "--selftest" in sys.argv else main("--dry" in sys.argv)
