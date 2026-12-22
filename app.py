import json, os, re, subprocess, threading, time, urllib.request
from pathlib import Path
from flask import Flask, abort, request, send_from_directory

DATA = Path(os.environ.get("DATA", "/data"))
MUSIC, CONFIG, LIKES = DATA / "music", DATA / "config.json", DATA / "likes.json"
LISTS, SKIPPED = DATA / "playlists.json", DATA / "skipped.json"
TOKEN = os.environ.get("SC_TOKEN", "")
FORMATS = ("original", "mp3", "m4a", "opus")
SOURCES = ("likes", "playlists", "reposts")
HOURS = (0.5, 1, 6, 12, 24)
AUDIO = (".m4a", ".mp3", ".opus", ".ogg", ".flac", ".wav", ".aiff")
DEFAULTS = {"url": "", "hours": 6, "format": "original", "original": False,
            "max_minutes": 20, "sources": ["likes", "playlists"], "notify": ""}
AUTH = ["--username", "oauth", "--password", TOKEN] if TOKEN else []
app = Flask(__name__, static_folder=None)
state = {"running": False, "log": [], "last": 0, "done": 0, "total": 0, "result": ""}
lock = threading.Lock()


def load(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def likes_url(raw):
    url = raw.strip().split("?")[0].rstrip("/")
    url = url.replace("https://m.soundcloud.com/", "https://soundcloud.com/")
    name = url.removeprefix("https://soundcloud.com/").removesuffix("/likes")
    name = name.removesuffix("/reposts").removesuffix("/sets")
    if not url.startswith("https://soundcloud.com/") or not name or "/" in name:
        raise ValueError("expected https://soundcloud.com/yourname")
    return f"https://soundcloud.com/{name}/likes"


def log(line):
    state["log"] = state["log"][-199:] + [line.rstrip()]


def config():
    return {**DEFAULTS, **load(CONFIG, {})}


def format_args(c):
    best = "ba[format_id!*=preview]"
    args = ["-f", f"download/{best}" if c["original"] else best]
    if c["format"] != "original":
        args += ["-x", "--audio-format", c["format"], "--audio-quality", "0"]
    elif c["original"]:  # wav/aiff can't hold cover art; flac is the same audio
        args += ["-x", "--audio-format", "wav>flac/aiff>flac/best"]
    return args


def pending(tracks, max_minutes=0):
    # yt-dlp can't tell a SoundCloud id from its URL, so skip saved ones here or it refetches every like
    done = DATA / "done.txt"
    have = {l.split()[-1] for l in done.read_text().splitlines() if l} if done.exists() else set()
    long = {i for i, secs in load(SKIPPED, {}).items() if max_minutes and secs > max_minutes * 60}
    return [e for e in tracks if str(e["id"]) not in have | long]


def flat(url):
    r = subprocess.run(["yt-dlp", *AUTH, "--flat-playlist", "-J", url], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr[-1000:] or f"could not read {url}")
    return json.loads(r.stdout)


def download(urls, c, extra=()):
    (DATA / "batch.txt").write_text("\n".join(urls))
    p = subprocess.Popen(
        ["yt-dlp", *extra, *format_args(c), "-i", "--newline", "--no-progress",
         "--download-archive", str(DATA / "done.txt"), "--embed-metadata", "--embed-thumbnail",
         "--write-info-json", "--write-thumbnail", "--sleep-requests", "1",
         "-o", str(MUSIC / "%(uploader).80B - %(title).120B [%(id)s].%(ext)s"),
         "-a", str(DATA / "batch.txt")],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in p.stdout:
        log(line)
        if line.startswith(("[soundcloud] Extracting URL", "[youtube] Extracting URL")):
            state["done"] += 1
    p.wait()


def notify(url, message):
    if not url:
        return
    discord = "discord.com/api/webhooks/" in url
    body = json.dumps({"content": message[:1900]}) if discord else message
    headers = {"Content-Type": "application/json" if discord else "text/plain; charset=utf-8",
               "User-Agent": "sound-non-cloud"}
    try:
        urllib.request.urlopen(urllib.request.Request(url, body.encode(), headers), timeout=15)
    except Exception as e:
        log(f"Notification failed: {type(e).__name__}")


def safe_name(title):
    return re.sub(r"[^\w \-().]", "_", title or "").strip(" .")[:80] or "playlist"


def read_playlists(c, liked_sets):
    urls = list(liked_sets)
    try:
        urls += [e["url"] for e in flat(c["url"].removesuffix("likes") + "sets")["entries"]]
    except Exception as e:
        log(f"Couldn't list your playlists: {e}")
    old, found, tracks = load(LISTS, {}), {}, {}
    for url in dict.fromkeys(urls):
        try:
            data = flat(url)
        except Exception as e:
            log(f"Couldn't read playlist: {e}")
            found.update({k: v for k, v in old.items() if v.get("url") == url})
            continue
        found[str(data["id"])] = {"url": url, "title": data.get("title"),
                                  "ids": [str(t["id"]) for t in data["entries"]]}
        tracks.update({str(t["id"]): t for t in data["entries"]})
    if "reposts" in old:
        found["reposts"] = old["reposts"]
    LISTS.write_text(json.dumps(found))
    return list(tracks.values())


def read_reposts(c):
    entries = flat(c["url"].removesuffix("likes") + "reposts")["entries"]
    tracks = [e for e in entries if "/sets/" not in e["url"]]
    lists = load(LISTS, {})
    lists["reposts"] = {"title": "Reposts", "ids": [str(e["id"]) for e in tracks]}
    LISTS.write_text(json.dumps(lists))
    return tracks


def write_playlists():
    files = {t["id"]: t["file"] for t in library()}
    for key, pl in load(LISTS, {}).items():
        lines = [files[i] for i in pl["ids"] if i in files]
        if lines:
            (MUSIC / f"{safe_name(pl['title'])} [{key}].m3u8").write_text("#EXTM3U\n" + "\n".join(lines) + "\n")


def sync():
    if not lock.acquire(blocking=False):
        return
    state.update(running=True, log=[], done=0, total=0, result="")
    try:
        c = config()
        if not c["url"]:
            return log("Set your profile URL first.")
        MUSIC.mkdir(parents=True, exist_ok=True)
        log("Reading likes...")
        entries = flat(c["url"])["entries"]
        before = load(LIKES, [])
        tracks = [e for e in entries if "/sets/" not in e["url"]]
        if before and not tracks:  # a glitch must not mark the whole library as removed
            raise RuntimeError("SoundCloud returned no likes; keeping the last list")
        now = [str(e["id"]) for e in tracks]
        LIKES.write_text(json.dumps(now))
        missing = set(before) - set(now)
        if missing:
            names = [f"- {t['title']} by {t['artist']}" for t in library() if t["id"] in missing]
            notify(c["notify"], f"{len(missing)} song(s) left your SoundCloud likes (removed or unliked)\n"
                   + "\n".join(names))
        # likes are always read (for the removed check) but only downloaded if selected
        if "likes" not in c["sources"]:
            tracks = []
        if "playlists" in c["sources"]:
            tracks += read_playlists(c, [e["url"] for e in entries if "/sets/" in e["url"]])
        if "reposts" in c["sources"]:
            tracks += read_reposts(c)
        tracks = list({str(t["id"]): t for t in tracks}.values())
        new = pending(tracks, c["max_minutes"])
        state["total"] = len(new)
        log(f"{len(tracks)} tracks, {len(new)} to download.")
        if new:
            limit = c["max_minutes"] * 60
            seen = DATA / "durations.txt"
            seen.unlink(missing_ok=True)
            args = ["--print-to-file", "pre_process:%(id)s %(duration)s", str(seen)]
            if limit:
                args += ["--match-filter", f"duration<=?{limit}"]
            download([e["url"] for e in new], c, AUTH + args)
            skipped = load(SKIPPED, {})
            for line in seen.read_text().splitlines() if seen.exists() else []:
                key, _, secs = line.partition(" ")
                if secs.replace(".", "", 1).isdigit():
                    skipped[key] = float(secs)
            SKIPPED.write_text(json.dumps(skipped))
            failed = len(pending(new, c["max_minutes"]))
            long = len(pending(new)) - failed
            state["result"] = (f"Saved {len(new) - failed - long} new."
                               + (f" {long} over {c['max_minutes']} min skipped." if long else "")
                               + (f" {failed} failed, will retry." if failed else ""))
        else:
            state["result"] = "Nothing new."
        write_playlists()
    except Exception as e:
        state["result"] = "Check failed. See the log."
        log(f"Error: {e}")
    finally:
        state.update(running=False, last=time.time())
        lock.release()


def rescue(video):
    if not lock.acquire(blocking=False):
        return
    state.update(running=True, log=[], done=0, total=1, result="")
    try:
        MUSIC.mkdir(parents=True, exist_ok=True)
        # -x: YouTube audio arrives as .webm, which can't hold cover art
        download([f"https://www.youtube.com/watch?v={video}"], config(), ["-x"])
        state["result"] = "Couldn't get that one. See the log." if pending([{"id": video}]) else "Saved from YouTube."
    finally:
        state.update(running=False)
        lock.release()


def library():
    liked = {i: n for n, i in enumerate(load(LIKES, []))}
    listed = {i for pl in load(LISTS, {}).values() for i in pl["ids"]}
    files = {}
    for p in MUSIC.glob("*"):
        stem, _, ext = p.name.rpartition(".")
        files.setdefault(stem, {})["." + ext] = p.name
    out = []
    for f in MUSIC.glob("*.info.json"):
        i = json.loads(f.read_text())
        sib = files[f.name.removesuffix(".info.json")]
        audio = next((sib[x] for x in AUDIO if x in sib), None)
        if not audio:
            continue
        keys = ("title", "genre", "upload_date", "duration", "view_count", "like_count",
                "license", "description", "tags", "webpage_url")
        key, youtube = str(i.get("id")), i.get("extractor_key") == "Youtube"
        out.append({**{k: i.get(k) for k in keys}, "id": key, "youtube": youtube, "artist": i.get("uploader"),
                    "file": audio, "art": sib.get(".jpg") or sib.get(".png"),
                    "size": (MUSIC / audio).stat().st_size, "added": f.stat().st_mtime,
                    "order": liked.get(key, len(liked)),
                    "gone": not youtube and bool(liked) and key not in liked and key not in listed})
    return sorted(out, key=lambda t: (t["order"], -t["added"]))


@app.get("/")
def index():
    return send_from_directory(app.root_path, "index.html")


@app.get("/api/state")
def get_state():
    c = config()
    return {**state, **c, "next": state["last"] + c["hours"] * 3600, "token": bool(TOKEN)}


@app.get("/api/tracks")
def tracks():
    return library()


@app.get("/music/<path:name>")
def music(name):
    if name.endswith((".json", ".m3u8")):
        abort(404)
    return send_from_directory(MUSIC, name, as_attachment="dl" in request.args)


# JSON-only POSTs: a cross-site form can't send them
@app.post("/api/settings")
def settings():
    body = request.get_json()
    if state["running"]:
        return {"error": "Wait for the current check to finish."}, 409
    try:
        url = likes_url(body["url"])
    except (ValueError, KeyError, AttributeError):
        return {"error": "Enter your profile link, like https://soundcloud.com/yourname"}, 400
    if body.get("format") not in FORMATS or body.get("hours") not in HOURS:
        return {"error": "Unknown format or interval."}, 400
    minutes, hook = body.get("max_minutes", 20), str(body.get("notify", "")).strip()
    if type(minutes) is not int or not 0 <= minutes <= 1000:
        return {"error": "Length limit must be 0 to 1000 minutes."}, 400
    sources = body.get("sources", DEFAULTS["sources"])
    if not isinstance(sources, list) or not sources or not all(x in SOURCES for x in sources):
        return {"error": "Pick at least one thing to save."}, 400
    if hook and not hook.startswith(("https://", "http://")):
        return {"error": "Notification link must start with https://"}, 400
    if url != config()["url"]:
        LIKES.unlink(missing_ok=True)
        LISTS.unlink(missing_ok=True)
    CONFIG.write_text(json.dumps({"url": url, "hours": body["hours"], "format": body["format"],
                                  "original": body.get("original") is True,
                                  "max_minutes": minutes, "sources": sources,
                                  "notify": hook}))
    start_sync()
    return {}


@app.post("/api/sync")
def check_now():
    request.get_json()
    start_sync()
    return {}


@app.post("/api/search")
def search():
    q = str(request.get_json().get("q", "")).strip()
    if q.startswith("https://soundcloud.com/"):  # old track link: its words are the best clue we have
        q = " ".join(q.split("?")[0].rstrip("/").split("/")[3:]).replace("-", " ")
    if not q:
        return {"error": "Type a title or paste an old link."}, 400
    try:
        found = flat(f"ytsearch5:{q[:200]}")["entries"]
    except RuntimeError:
        return {"error": "Search failed."}, 502
    return [{k: e.get(k) for k in ("id", "title", "channel", "duration")} for e in found]


@app.post("/api/rescue")
def rescue_start():
    video = str(request.get_json().get("id", ""))
    if not re.fullmatch(r"[\w-]{11}", video):
        return {"error": "Unknown video."}, 400
    if state["running"]:
        return {"error": "Wait for the current download to finish."}, 409
    threading.Thread(target=rescue, args=(video,), daemon=True).start()
    return {}


def start_sync():
    threading.Thread(target=sync, daemon=True).start()


def schedule():
    while True:
        c = config()
        if c["url"] and time.time() >= state["last"] + c["hours"] * 3600:
            sync()
        time.sleep(5)


if __name__ == "__main__":
    DATA.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=schedule, daemon=True).start()
    app.run(host="0.0.0.0", port=8000, threaded=True)
