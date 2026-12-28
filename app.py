import base64, functools, gzip, hashlib, json, os, re, shutil, subprocess, threading, time, unicodedata, urllib.request
from pathlib import Path
from flask import Flask, abort, request, send_from_directory

DATA = Path(os.environ.get("DATA", "/data"))
MUSIC, CONFIG, LIKES = DATA / "music", DATA / "config.json", DATA / "likes.json"
LISTS, SKIPPED = DATA / "playlists.json", DATA / "skipped.json"
FAILED = DATA / "failed.json"  # track URL -> why it could not be saved
HOMES = DATA / "folders.json"  # track id -> folder of the link it came from
STATUS = DATA / "status.json"  # link URL -> its songs and past checks
STREAMED = DATA / "streamed.json"  # song id -> format, saved signed out though the artist offers the original
ALERTS = DATA / "token.json"  # which token alerts went out; holds a hash, never the token
TOKEN = os.environ.get("SC_TOKEN", "")
FORMATS = ("original", "mp3", "m4a", "opus")
SOURCES = ("likes", "playlists", "reposts")
HOURS = (0.5, 1, 6, 12, 24)
AUDIO = (".m4a", ".mp3", ".opus", ".ogg", ".flac", ".wav", ".aiff")
# settings every link has on its own
DEFAULTS = {"hours": 6, "format": "original", "original": False, "max_minutes": 20,
            "sources": ["likes", "playlists"], "name": ""}
AUTH = ["--username", "oauth", "--password", TOKEN] if TOKEN else []
EMBED = ["--embed-metadata", "--embed-thumbnail",
         # SoundCloud tracks rarely have an album; tag them as singles so players don't lump them together
         "--parse-metadata", "%(album,title)s:%(meta_album)s",
         "--parse-metadata", "%(album_artist,artist,uploader)s:%(meta_album_artist)s",
         "--write-info-json", "--write-thumbnail", "--sleep-requests", "1"]
app = Flask(__name__, static_folder=None)
state = {"running": False, "log": [], "last": 0, "checked": {}, "done": 0, "total": 0, "result": "",
         "queue": [], "link": "", "base": 0, "size": 0}
warnings = []  # parts of the link being read that could not be read
live = {}  # link URL -> {song id: URL}, for links read in the running check
WEEK = 7 * 86400
lock = threading.Lock()
signin = {"rejected": None}  # what SoundCloud said last: True, False, or None when not asked yet
wake = threading.Event()  # look at the token again now
restart, current = threading.Event(), None  # set when settings change mid-check


def load(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def likes_url(raw):
    url = raw.strip().split("?")[0].rstrip("/")
    url = url.replace("https://m.soundcloud.com/", "https://soundcloud.com/")
    name = url.removeprefix("https://soundcloud.com/").removesuffix("/likes")
    name = name.removesuffix("/reposts").removesuffix("/sets").removesuffix("/tracks")
    if not url.startswith("https://soundcloud.com/") or not name or "/" in name:
        raise ValueError("expected https://soundcloud.com/yourname")
    return f"https://soundcloud.com/{name}/likes"


def log(line):
    state["log"] = state["log"][-199:] + [f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {line.rstrip()}"]


def config():
    raw = load(CONFIG, {})
    links = raw.get("links") or ([raw["url"]] if raw.get("url") else [])
    links = links + raw.get("artists", [])
    # older settings were plain URLs sharing one set of options
    shared = {k: raw.get(k, v) for k, v in DEFAULTS.items()}
    return {"links": [{**shared, "url": x} if isinstance(x, str) else {**DEFAULTS, **x} for x in links],
            "notify": raw.get("notify", ""), "safe_names": raw.get("safe_names") is True}


def tidy(raw):
    """A pasted link as the app or mobile site gives it: share links, m./www., tracking parameters."""
    url = raw.strip()
    if "://" not in url:
        url = "https://" + url
    if url.startswith(("https://on.soundcloud.com/", "http://on.soundcloud.com/")):
        req = urllib.request.Request("https://" + url.split("://", 1)[1], headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                url = r.geturl()
        except OSError:
            raise ValueError("Couldn't open that share link. Try again, or paste the full link.")
    url = url.split("?")[0].split("#")[0].rstrip("/")
    return re.sub(r"^https?://((www|m)\.)?soundcloud\.com", "https://soundcloud.com", url)


def link(raw):
    """A playlist link stays as it is; anything else must be a profile."""
    url = raw.strip().split("?")[0].rstrip("/").replace("https://m.soundcloud.com/", "https://soundcloud.com/")
    if re.fullmatch(r"https://soundcloud\.com/[\w-]+/sets/[\w-]+(/s-\w+)?", url):
        return url
    return likes_url(url)


def likes_by_account():
    saved = load(LIKES, {})
    if isinstance(saved, list):  # old format: one account
        saved = {(config()["links"] or [{"url": ""}])[0]["url"]: saved}
    return saved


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
    have = done_ids()
    long = {i for i, secs in load(SKIPPED, {}).items() if max_minutes and secs > max_minutes * 60}
    return [e for e in tracks if str(e["id"]) not in have | long]


def token_expiry():
    """When the token runs out, if it is a kind that says so."""
    try:
        part = TOKEN.split(".")[1]
        return float(json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))["exp"])
    except (IndexError, KeyError, TypeError, ValueError):
        return None


def token_status():
    if not TOKEN:
        return "none"
    expires = token_expiry()
    if signin["rejected"] or (expires and expires <= time.time()):
        return "bad"
    return "unknown" if signin["rejected"] is None else "ok"


def token_works():
    return token_status() not in ("none", "bad")


def note_signin(url, result):
    """yt-dlp signs in on every run, so its warnings say whether the token still works."""
    if not TOKEN or not url.startswith("https://soundcloud.com/"):
        return
    if "authorization token is invalid" in result.stderr:
        if not re.search(r"HTTP Error 40[01]", result.stderr):
            return  # it prints the same warning when the network fails
        signin["rejected"] = True
    elif not result.returncode:
        signin["rejected"] = False
    else:
        return
    wake.set()


def missed():
    """Saved songs whose original is waiting for a working sign-in."""
    return len(load(STREAMED, {}).keys() & done_ids())


def check_token():
    """One alert per token, and only when a new one would get something."""
    if token_status() != "bad" or state["running"]:  # mid-check the count is still growing
        return
    mark = hashlib.sha256(TOKEN.encode()).hexdigest()[:16]
    count = missed()
    if not count or load(ALERTS, {}).get("token") == mark:
        return
    message = (f"sound-non-cloud: {count} song(s) saved as stream copies because your SoundCloud sign-in expired. "
               "To get the originals, put a new oauth_token in SC_TOKEN in .env, run docker compose up -d, "
               "then press Get originals on the Activity page.")
    if notify(config()["notify"], message):  # not sent (or no link yet): try again next time
        ALERTS.write_text(json.dumps({"token": mark}))


def watch_token():
    links = config()["links"]
    if token_status() == "unknown" and links:  # a new token: ask now, not at the next link check
        url = links[0]["url"]
        note_signin(url, subprocess.run(["yt-dlp", *AUTH, "--flat-playlist", "--playlist-end", "1", "-J", url],
                                        capture_output=True, text=True))
    while True:
        try:
            check_token()
        except Exception as e:
            log(f"Token check failed: {type(e).__name__}")
        wake.wait(60)
        wake.clear()


def flat(url):
    r = subprocess.run(["yt-dlp", *AUTH, "--flat-playlist", "-J", url], capture_output=True, text=True)
    note_signin(url, r)
    if r.returncode:
        raise RuntimeError(r.stderr[-1000:] or f"could not read {url}")
    return json.loads(r.stdout)


def record(url, reason):
    """Remember why a track failed; no reason means it went through this time."""
    failed = load(FAILED, {})
    if reason:
        failed[url] = [reason, time.time()]
    elif failed.pop(url, None) is None:
        return
    tmp = FAILED.with_suffix(".tmp")
    tmp.write_text(json.dumps(failed))
    tmp.replace(FAILED)


def failure(value):
    return value if isinstance(value, list) else [value, 0]  # older entries are just the reason


def failures_by_id(maps, failed):
    """The same song can have a different URL in each link, so match failures by id."""
    out = {}
    for tracks in maps:
        for i, url in tracks.items():
            if url in failed and failure(failed[url])[1] >= out.get(i, ["", -1])[1]:
                out[i] = failure(failed[url])
    return out


def hopeless(entry):
    """Failed for a reason that won't change soon; retrying every check would hammer SoundCloud."""
    reason, at = entry
    kind = why(reason)[0]
    return kind != "other" and not (kind == "preview" and token_works()) and time.time() - at < WEEK


def error_text(e):
    lines = [x for x in str(e).splitlines() if x.strip()]
    line = next((x for x in reversed(lines) if x.startswith("ERROR:")), lines[-1] if lines else type(e).__name__)
    return re.sub(r"^ERROR: (\[[^\]]+\] [^ ]+: )?", "", line.strip())[:200]


def done_ids():
    done = DATA / "done.txt"
    return {l.split()[-1] for l in done.read_text().splitlines() if l} if done.exists() else set()


def add_run(url, run, **keep):
    """Append one finished check to a link's history; keyword values replace what the link holds."""
    status = load(STATUS, {})
    entry = status.get(url, {})
    runs = entry.get("runs", [])
    quiet = lambda r: r["ok"] and not (r["saved"] or r["added"] or r["removed"] or r["warnings"])
    if runs and quiet(run) and quiet(runs[-1]):  # nothing happened twice: keep only the newer one
        runs = runs[:-1]
    status[url] = {**entry, **keep, "runs": (runs + [{"at": time.time(), **run}])[-20:]}
    tmp = STATUS.with_suffix(".tmp")
    tmp.write_text(json.dumps(status))
    tmp.replace(STATUS)


def finish_run(url, info_):
    """Record what one link's check did, once its downloads are over."""
    opts, new = info_["opts"], info_["new"]
    done = done_ids()
    saved = [str(e["id"]) for e in new if str(e["id"]) in done]
    # reading the library walks the whole disk, too slow to do for every quiet link
    titles = {t["id"]: f"{t['title']} by {t['artist']}" for t in library()} if saved or info_["removed"] else {}
    failed = len(pending(new, opts["max_minutes"]))
    entry = load(STATUS, {}).get(url, {})
    # outlives the 20 kept checks; a song that comes back leaves the list
    gone = {**entry.get("gone", {}),
            **{i: {"at": time.time(), "url": entry.get("tracks", {}).get(i)} for i in info_["removed"]}}
    add_run(url, {"ok": True, "warnings": info_["warnings"], "added": info_["added"],
                  "saved": len(saved), "saved_titles": [titles[i] for i in saved if i in titles][:20],
                  "removed": len(info_["removed"]),
                  "removed_titles": [titles[i] for i in info_["removed"] if i in titles][:20],
                  "failed": failed, "long": len(pending(new)) - failed},
            tracks=info_["tracks"], sources=opts["sources"],
            gone={i: g for i, g in gone.items() if i not in info_["tracks"]})


def save_streamed(songs):
    tmp = STREAMED.with_suffix(".tmp")
    tmp.write_text(json.dumps(songs))
    tmp.replace(STREAMED)


def download(urls, c, folder, extra=()):
    global current
    (DATA / "batch.txt").write_text("\n".join(urls))
    p = subprocess.Popen(
        ["yt-dlp", *extra, *format_args(c), "-i", "--newline", "--no-progress",
         "--download-archive", str(DATA / "done.txt"), *EMBED,
         "-o", str(MUSIC / dirname(folder) / "%(uploader).80B - %(title).120B [%(id)s].%(ext)s"),
         "-a", str(DATA / "batch.txt")],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    current = p
    if restart.is_set():
        p.terminate()
    url = reason = track = None
    for line in p.stdout:
        log(line)
        if m := re.match(r"\[soundcloud\] (\d+): ", line):
            track = m[1]
        elif "Original download format is only available" in line and c["original"] and track:
            save_streamed({**load(STREAMED, {}), track: c["format"]})
        if line.startswith("[soundcloud] Extracting URL: "):
            if url:
                record(url, reason)
            url, reason = line.split(": ", 1)[1].strip(), None
        elif line.startswith("ERROR:"):
            reason = re.sub(r"^ERROR: (\[[^\]]+\] [^ ]+: )?", "", line.strip())[:200]
        if line.startswith(("[soundcloud] Extracting URL", "[youtube] Extracting URL")):
            state["done"] += 1
    p.wait()
    if url and not restart.is_set():
        record(url, reason)


def notify(url, message):
    """True when the alert was delivered."""
    if not url:
        return False
    discord = "discord.com/api/webhooks/" in url
    body = json.dumps({"content": message[:1900]}) if discord else message
    headers = {"Content-Type": "application/json" if discord else "text/plain; charset=utf-8",
               "User-Agent": "sound-non-cloud"}
    try:
        urllib.request.urlopen(urllib.request.Request(url, body.encode(), headers), timeout=15)
        return True
    except Exception as e:
        log(f"Notification failed: {type(e).__name__}")
        return False


def safe_name(title):
    return re.sub(r'[/\\%<>:"|?*\x00-\x1f]', "_", title or "").strip(" .")[:80] or "playlist"


# full-width stand-ins (yt-dlp writes these for : ? | and so on) back to plain characters
LOOKALIKE = {**{0xFF01 + i: 0x21 + i for i in range(94)}, ord("\u29f8"): "-", ord("\u29f9"): "-"}


def whole(name):
    """No letter a Mac stores as two parts: Finder asks WebDAV for the split form and the copy stops there.
    Accents go, Korean is spelled out in Latin letters."""
    split = lambda s: unicodedata.normalize("NFD", s)
    name = "".join(unicodedata.name(ch).split()[-1].lower() if "\uac00" <= ch <= "\ud7a3" else ch
                   for ch in unicodedata.normalize("NFC", name))
    name = unicodedata.normalize("NFC", re.sub("[\u0300-\u036f\u3099\u309a]", "", split(name)))
    while split(name) != name:  # Arabic, Hindi, Bengali...: keep the main part of the letter
        name = unicodedata.normalize("NFC", "".join(split(ch)[0] for ch in name))
    return name


# letters and marks that show nothing: Hangul fillers, Khmer and Mongolian helpers, variation selectors
BLANK = re.compile("[\u115f\u1160\u3164\uffa0\u17b4\u17b5\u180b-\u180f\ufe00-\ufe0f\U000e0100-\U000e01ef]")


def plain(name):
    """A name that copies anywhere. Other letters stay; no NFKC, it splits Thai vowels."""
    out, marks = [], 0
    for ch in BLANK.sub("", whole(name)).translate(LOOKALIKE):
        kind = unicodedata.category(ch)
        marks = marks + 1 if kind[0] == "M" else 0
        # control and invisible characters, emoji and symbols, and "glitch text" mark piles
        if kind in ("Cc", "Cf", "Co", "Cn", "Cs", "So") or marks > 3:
            continue
        out.append("-" if ch in '\\/:*?"<>|' else ch)
    new = " ".join("".join(out).split()).strip(" .")
    if re.fullmatch(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", new, re.I):  # Windows keeps these for itself
        new = "_" + new
    # Korean grows when spelled out and a name may be 255 bytes: shorten the title, keep " [id].ext"
    cut = re.search(r"( \[[^\[\]]+\](\.info)?\.\w+)?$", new).start()
    if len(new[:cut].encode()) > 205:
        new = new[:cut].encode()[:205].decode(errors="ignore").rstrip(" .") + new[cut:]
    return new if new == name else plain(new)  # dropping a character can join its neighbours


def dirname(folder):
    if not config()["safe_names"]:
        return folder
    name = plain(folder) or "Other"
    # a Mac treats "Name" and "name" as one folder, so reuse the one already there
    there = sorted(d.name for d in MUSIC.iterdir() if d.is_dir() and d.name.casefold() == name.casefold())
    return there[0] if there else name


def make_names_safe():
    """Rename saved files when the switch is on; data/renamed.log keeps old and new names."""
    if not config()["safe_names"] or not MUSIC.exists():
        return
    folders, done = {}, []
    for d in sorted(p for p in MUSIC.iterdir() if p.is_dir()):
        name = plain(d.name) or "Other"
        folders[d.name] = folders.setdefault(name.casefold(), name)
    for f in sorted(p for p in MUSIC.rglob("*") if p.is_file()):
        if f.name.startswith("._") or f.name == ".DS_Store" or f.suffix in (".part", ".ytdl"):
            continue
        parts = f.relative_to(MUSIC).parts
        new = MUSIC.joinpath(*[folders.get(x, x) for x in parts[:-1]], plain(f.name))
        if new != f and not new.exists():
            new.parent.mkdir(exist_ok=True)
            f.rename(new)
            done.append(f"{f.relative_to(MUSIC)}\t{new.relative_to(MUSIC)}\n")
    for d in MUSIC.iterdir():
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()
    if done:
        with (DATA / "renamed.log").open("a") as out:
            out.writelines(done)
        log(f"Renamed {len(done)} files to safe names.")


def read_account(c, account, lists):
    """Tracks to save from one account; records its likes, playlists and reposts."""
    base = account.removesuffix("likes")
    entries = flat(account)["entries"]
    likes = likes_by_account()
    before = likes.get(account, [])
    singles = [e for e in entries if "/sets/" not in e["url"]]
    if before and not singles:  # a glitch must not mark the whole library as removed
        raise RuntimeError("SoundCloud returned no likes; keeping the last list")
    likes[account] = [str(e["id"]) for e in singles]
    LIKES.write_text(json.dumps(likes))
    missing = set(before) - {i for ids in likes.values() for i in ids}
    if missing:
        names = [f"- {t['title']} by {t['artist']}" for t in library() if t["id"] in missing]
        notify(c["notify"], f"{len(missing)} song(s) left your SoundCloud likes (removed or unliked)\n"
               + "\n".join(names))
    # likes are always read (for the removed check) but only downloaded if selected
    tracks = singles if "likes" in c["sources"] else []
    if "playlists" in c["sources"]:
        urls = [e["url"] for e in entries if "/sets/" in e["url"]]
        try:
            urls += [e["url"] for e in flat(base + "sets")["entries"]]
        except Exception as e:
            warnings.append(f"Couldn't list playlists: {error_text(e)}")
            log(warnings[-1])
        for url in dict.fromkeys(urls):
            tracks += read_playlist(url, lists)
    if "reposts" in c["sources"]:
        reposts = [e for e in flat(base + "reposts")["entries"] if "/sets/" not in e["url"]]
        name = base.rstrip("/").rsplit("/", 1)[1]
        lists[f"reposts-{name}"] = {"title": f"Reposts by {name}", "ids": [str(e["id"]) for e in reposts]}
        tracks += reposts
    return tracks


def read_playlist(url, lists):
    try:
        data = flat(url)
    except Exception as e:
        warnings.append(f"Couldn't read {url.removeprefix('https://soundcloud.com/')}: {error_text(e)}")
        log(warnings[-1])
        return []
    lists[str(data["id"])] = {"url": url, "title": data.get("title"),
                              "ids": [str(t["id"]) for t in data["entries"]]}
    LISTS.write_text(json.dumps(lists))
    return data["entries"]


def read_artist(c, url, lists):
    """Every upload of one artist."""
    name = url.split("/")[3]
    tracks = [e for e in flat(url)["entries"] if "/sets/" not in e["url"]]
    before = lists.get(f"artist-{name}", {}).get("ids", [])
    if before and not tracks:
        raise RuntimeError("SoundCloud returned no songs; keeping the last list")
    ids = [str(e["id"]) for e in tracks]
    lists[f"artist-{name}"] = {"title": f"All songs by {name}", "ids": ids}
    missing = set(before) - set(ids)
    if missing:
        names = [f"- {t['title']}" for t in library() if t["id"] in missing]
        notify(c["notify"], f"{name} removed {len(missing)} song(s)\n" + "\n".join(names))
    return tracks


def organize(homes):
    """Move each saved song (audio, cover, details) into its link's folder."""
    for f in list(MUSIC.rglob("*.info.json")):
        data = info(f, f.stat().st_mtime_ns)
        folder = "From YouTube" if data["extractor_key"] == "Youtube" else homes.get(str(data["id"]))
        folder = folder and dirname(folder)
        if not folder or f.parent == MUSIC / folder:
            continue
        stem = f.name.removesuffix(".info.json")
        (MUSIC / folder).mkdir(exist_ok=True)
        for ext in (*AUDIO, ".jpg", ".png", ".webp", ".info.json"):
            old = f.parent / (stem + ext)
            if old.exists():
                shutil.move(old, MUSIC / folder / old.name)


def write_playlists():
    files = {t["id"]: t["file"] for t in library()}
    for key, pl in load(LISTS, {}).items():
        lines = [files[i] for i in pl["ids"] if i in files]
        if lines:
            name = f"{safe_name(pl['title'])} [{key}].m3u8"
            (MUSIC / (plain(name) if config()["safe_names"] else name)).write_text("#EXTM3U\n" + "\n".join(lines) + "\n")


def read_durations(seen):
    skipped = load(SKIPPED, {})
    for line in seen.read_text().splitlines() if seen.exists() else []:
        key, _, secs = line.partition(" ")
        if secs.replace(".", "", 1).isdigit():
            skipped[key] = float(secs)
    SKIPPED.write_text(json.dumps(skipped))


def sync(only=None):
    """Check all links, or only the URLs that are due."""
    if not lock.acquire(blocking=False):
        return
    restart.clear()
    state.update(running=True, log=[], done=0, total=0, result="", queue=[], link="", size=0)
    todo = []
    try:
        c = config()
        todo = [x for x in c["links"] if only is None or x["url"] in only]
        if not todo:
            return log("Add a link first.")
        # artists first, so their songs land in the artist's folder even if also liked
        todo.sort(key=lambda x: not x["url"].endswith("/tracks"))
        MUSIC.mkdir(parents=True, exist_ok=True)
        log("Reading your links...")
        state["queue"] = [x["url"] for x in todo]
        history = load(STATUS, {})
        # entries for removed links stay, so their songs aren't marked as removed
        lists, homes, plan, queued, broken = load(LISTS, {}), {}, [], set(), 0
        for item in todo:
            url, opts = item["url"], {**item, "notify": c["notify"]}
            state["link"] = url
            warnings.clear()
            try:
                if url.endswith("/tracks"):
                    found, folder = read_artist(opts, url, lists), url.split("/")[3]
                elif "/sets/" in url:
                    found = read_playlist(url, lists)
                    if warnings:
                        raise RuntimeError(warnings[-1])
                    folder = next((p["title"] for p in lists.values() if p.get("url") == url), None)
                else:
                    found, folder = read_account(opts, url, lists), url.split("/")[3]
            except Exception as e:
                broken += 1
                log(f"Error reading {url}: {e}")
                add_run(url, {"ok": False, "error": error_text(e)})
                continue
            found = list({str(t["id"]): t for t in found}.values())
            for t in found:
                homes.setdefault(str(t["id"]), safe_name(folder))
            now_ = {str(t["id"]): t.get("url") for t in found}
            known = failures_by_id([e.get("tracks", {}) for e in history.values()] + [now_], load(FAILED, {}))
            new = [t for t in pending(found, opts["max_minutes"]) if str(t["id"]) not in queued
                   and not (str(t["id"]) in known and hopeless(known[str(t["id"])]))]
            queued.update(str(t["id"]) for t in new)
            before = history.get(url, {})
            old = before.get("tracks", {})
            removed = []
            if warnings:  # a half-read link must not look like songs were removed
                now_ = {**old, **now_}
            elif before.get("sources") == opts["sources"]:
                removed = [i for i in old if i not in now_]
            live[url] = now_
            plan.append({"url": url, "opts": opts, "new": new, "tracks": now_, "removed": removed,
                         "added": len(now_.keys() - old.keys()) if old else 0, "warnings": list(warnings)})
        if broken == len(todo):
            raise RuntimeError("no link could be read")
        LISTS.write_text(json.dumps(lists))
        homes = {**load(HOMES, {}), **homes}
        for key, pl in lists.items():
            if key.startswith("artist-"):
                homes.update({i: safe_name(key.removeprefix("artist-")) for i in pl["ids"]})
        HOMES.write_text(json.dumps(homes))
        organize(homes)
        state["total"] = len(queued)
        log(f"{len(queued)} to download.")
        if queued:
            seen = DATA / "durations.txt"
            seen.unlink(missing_ok=True)
            for p in plan:
                opts, new = p["opts"], p["new"]
                state.update(link=p["url"], base=state["done"], size=len(new))
                args = ["--print-to-file", "pre_process:%(id)s %(duration)s", str(seen)]
                if opts["max_minutes"]:
                    args += ["--match-filter", f"duration<=?{opts['max_minutes'] * 60}"]
                folders = {}
                for e in new:
                    folders.setdefault(homes.get(str(e["id"]), "Other"), []).append(e["url"])
                for folder, urls in folders.items():
                    if restart.is_set():
                        return log("Settings changed, starting again.")
                    download(urls, opts, folder, AUTH + args)
                if restart.is_set():
                    return log("Settings changed, starting again.")
                read_durations(seen)
                finish_run(p["url"], p)
            if restart.is_set():
                return log("Settings changed, starting again.")
            failed = sum(len(pending(p["new"], p["opts"]["max_minutes"])) for p in plan)
            long = sum(len(pending(p["new"])) for p in plan) - failed
            state["result"] = (f"Saved {len(queued) - failed - long} new."
                               + (f" {long} too long, skipped." if long else "")
                               + (f" {failed} couldn't be saved." if failed else ""))
        else:
            for p in plan:
                finish_run(p["url"], p)
            state["result"] = "Nothing new."
        make_names_safe()
        write_playlists()
    except Exception as e:
        state["result"] = "Check failed. See the log."
        log(f"Error: {e}")
    finally:
        now = time.time()
        if not restart.is_set():  # an interrupted check is still due
            state["checked"] = {**state["checked"], **{x["url"]: now for x in todo}}
        live.clear()
        state.update(running=False, last=now, queue=[], link="", size=0)
        lock.release()


def rescue(video):
    if not lock.acquire(blocking=False):
        return
    restart.clear()
    state.update(running=True, log=[], done=0, total=1, result="")
    try:
        MUSIC.mkdir(parents=True, exist_ok=True)
        # -x: YouTube audio arrives as .webm, which can't hold cover art
        download([f"https://www.youtube.com/watch?v={video}"], DEFAULTS, "From YouTube", ["-x"])
        make_names_safe()
        state["result"] = "Couldn't get that one. See the log." if pending([{"id": video}]) else "Saved from YouTube."
    finally:
        state.update(running=False)
        lock.release()


def seconds(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    try:
        return float(r.stdout)
    except ValueError:
        return 0


def fetch_original(song, fmt):
    """Swap one saved song for the artist's file: "got", "none" (not on offer), "failed" or "signed out"."""
    tmp = DATA / "originals-tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    args = format_args({"format": fmt, "original": True})
    args[args.index("-f") + 1] = "download"
    r = subprocess.run(["yt-dlp", *AUTH, *args, *EMBED, "-o", str(tmp / "new.%(ext)s"), song["webpage_url"]],
                       capture_output=True, text=True)
    note_signin(song["webpage_url"], r)
    if not token_works():
        return "signed out"
    new = {f.name.removeprefix("new"): f for f in tmp.glob("new.*")}
    audio = [x for x in new if x in AUDIO]
    if r.returncode or len(audio) != 1:
        log(f"{song['title']}: {error_text(r.stderr)}")
        # a network error also ends in "not available", so only believe it without one
        return "none" if "Requested format is not available" in r.stderr and "HTTP Error" not in r.stderr else "failed"
    if seconds(new[audio[0]]) < 0.9 * (song["duration"] or 1):
        log(f"{song['title']}: the original is shorter than the saved copy, keeping the copy")
        return "none"
    old = MUSIC / song["file"]
    stem = old.name.removesuffix(old.suffix)
    details = old.with_name(stem + ".info.json")
    added = details.stat().st_mtime  # keeps the song's download date
    # details go last, and the old copy is removed only once everything new is in place
    for ext in sorted(new, key=lambda x: (x == ".info.json", x not in AUDIO)):
        part = old.with_name(stem + ext + ".part")
        shutil.move(new[ext], part)
        part.replace(old.with_name(stem + ext))
    os.utime(details, (added, added))
    for ext in AUDIO:
        if ext != audio[0]:
            old.with_name(stem + ext).unlink(missing_ok=True)
    return "got"


def originals():
    """Look again for originals of the songs that were saved while signed out."""
    if not lock.acquire(blocking=False):
        return
    restart.clear()
    waiting = load(STREAMED, {})
    count = {"got": 0, "none": 0, "failed": 0}
    state.update(running=True, log=[], done=0, total=len(waiting), result="", queue=[], link="", size=0)
    try:
        songs = {t["id"]: t for t in library()}
        for key, fmt in list(waiting.items()):
            if restart.is_set():
                break
            state["done"] += 1
            answer = fetch_original(songs[key], fmt) if key in songs else "none"
            if answer == "signed out":
                log("SoundCloud rejected the token, stopping.")
                break
            count[answer] += 1
            if answer != "failed":
                del waiting[key]
                save_streamed(waiting)
        state["result"] = (f"Got {count['got']} originals."
                           + (f" {count['none']} not on offer." if count["none"] else "")
                           + (f" {len(waiting)} left to try again." if waiting else ""))
    except Exception as e:
        state["result"] = "Getting originals failed. See the log."
        log(f"Error: {e}")
    finally:
        shutil.rmtree(DATA / "originals-tmp", ignore_errors=True)
        if count["got"]:
            write_playlists()
        state.update(running=False, last=time.time())
        lock.release()


KEYS = ("id", "extractor_key", "uploader", "title", "genre", "upload_date", "timestamp", "duration", "view_count",
        "like_count", "license", "description", "tags", "webpage_url")


@functools.lru_cache(maxsize=None)
def info(path, mtime):  # info.json files are big; parse each once
    data = json.loads(path.read_text())
    return {k: data.get(k) for k in KEYS}


def library():
    """Reading thousands of files takes seconds, so keep the list until a folder or a list changes."""
    key = [(d, os.stat(d).st_mtime_ns) for d, _, _ in os.walk(MUSIC)]
    key += [(str(f), f.stat().st_mtime_ns, f.stat().st_size) for f in (LIKES, LISTS, CONFIG) if f.exists()]
    return cached_library(str(key))


@functools.lru_cache(maxsize=1)
def cached_library(key):
    liked = {i: n for n, i in enumerate(i for ids in likes_by_account().values() for i in ids)}
    listed = {i for pl in load(LISTS, {}).values() for i in pl["ids"]}
    files = {}
    for p in MUSIC.rglob("*"):
        stem, _, ext = p.name.rpartition(".")
        files.setdefault((p.parent, stem), {})["." + ext] = p.relative_to(MUSIC).as_posix()
    out = []
    for f in MUSIC.rglob("*.info.json"):
        i = info(f, f.stat().st_mtime_ns)
        sib = files[(f.parent, f.name.removesuffix(".info.json"))]
        audio = next((sib[x] for x in AUDIO if x in sib), None)
        if not audio:
            continue
        key, youtube = str(i.get("id")), i.get("extractor_key") == "Youtube"
        out.append({**i, "id": key, "youtube": youtube, "artist": i.get("uploader"),
                    "file": audio, "art": sib.get(".jpg") or sib.get(".png"),
                    "size": (MUSIC / audio).stat().st_size, "added": f.stat().st_mtime,
                    "order": liked.get(key, len(liked)),
                    "gone": not youtube and bool(liked) and key not in liked and key not in listed})
    return sorted(out, key=lambda t: (t["order"], -t["added"]))


@app.get("/")
def index():
    return send_from_directory(app.root_path, "index.html")


def next_check(item):
    return state["checked"].get(item["url"], 0) + item["hours"] * 3600


@app.get("/api/state")
def get_state():
    c = config()
    return {**state, **c, "next": min(map(next_check, c["links"]), default=0), "token": token_works(),
            "token_status": token_status(), "token_expires": token_expiry(),
            "streamed": missed()}


@app.after_request
def small_json(res):
    """Compress JSON, and send an empty 304 when the browser already has it: the page polls."""
    if request.method != "GET" or res.status_code != 200 or res.mimetype != "application/json":
        return res
    res.add_etag()
    res.headers["Cache-Control"] = "no-cache"
    res.make_conditional(request)
    if res.status_code == 200 and "gzip" in request.headers.get("Accept-Encoding", ""):
        res.set_data(gzip.compress(res.get_data(), 5))
        res.headers["Content-Encoding"] = "gzip"
    return res


@app.get("/api/tracks")
def tracks():
    # descriptions are a third of the list; /api/info gives one when its song is opened
    return [{k: v for k, v in t.items() if k != "description"} for t in library()]


@app.get("/api/info")
def track_info():
    name = request.args.get("file")
    return {"description": next((t["description"] for t in library() if t["file"] == name), None)}


@app.get("/icon.<ext>")
def icon(ext):
    if ext not in ("svg", "png"):
        abort(404)
    return send_from_directory(app.root_path, f"icon.{ext}")


def why(reason):
    # our format filter skips previews, so "not available" means a preview is all there is
    if "DRM" in reason:
        return "drm", "Copy-protected (DRM) by SoundCloud"
    if "Requested format is not available" in reason:
        return "preview", "SoundCloud only offers a 30-second preview of this (Go+ track)"
    return ("geo" if "geo restriction" in reason else "other"), reason


@functools.lru_cache(maxsize=1)
def read_status(mtime):  # big with many links and polled often; parse once per change. Don't mutate.
    return load(STATUS, {})


def current_status():
    return read_status(STATUS.stat().st_mtime_ns if STATUS.exists() else 0)


@app.get("/api/links")
def link_status():
    c, status = config(), current_status()
    done, failed, skipped = done_ids(), load(FAILED, {}), load(SKIPPED, {})
    reasons = failures_by_id([e.get("tracks", {}) for e in status.values()] + list(live.values()), failed)
    out = []
    for item in c["links"]:
        url, entry = item["url"], status.get(item["url"], {})
        runs = entry.get("runs", [])
        counts = dict.fromkeys(("saved", "waiting", "long", "preview", "geo", "drm", "other"), 0)
        tracks = live.get(url, entry.get("tracks"))
        for i in tracks or {}:
            if i in done:
                counts["saved"] += 1
            elif item["max_minutes"] and skipped.get(i, 0) > item["max_minutes"] * 60:
                counts["long"] += 1
            else:
                counts[why(reasons[i][0])[0] if i in reasons else "waiting"] += 1
        streak = next((n for n, r in enumerate(reversed(runs)) if r["ok"]), len(runs))
        now = None
        if state["running"] and url == state["link"] and state["size"]:
            now = f"Downloading {min(max(state['done'] - state['base'], 1), state['size'])} of {state['size']}"
        elif state["running"] and url == state["link"]:
            now = "Reading from SoundCloud"
        elif state["running"] and url in state["queue"]:
            now = "In this check"
        elif state["checked"].get(url, 0) == 0:
            now = "Queued"
        last = runs[-1] if runs else None
        problem = ""
        if last and not last["ok"]:
            problem = (f"Failed {streak} checks in a row" if streak > 1 else "Last check failed") + f": {last['error']}"
        elif last:
            # a week, so an alert on the page doesn't vanish at the next check
            gone = sum(r.get("removed", 0) for r in runs if r["at"] > time.time() - WEEK)
            problem = ". ".join([*last["warnings"], *([f"{gone} song{'s' * (gone != 1)} removed in the last 7 days"] if gone else [])])
        out.append({"url": url, "now": now, "counts": counts, "known": tracks is not None, "problem": problem,
                    "last": last and last["at"], "next": next_check(item)})
    return out


@app.get("/api/runs")
def link_runs():
    return current_status().get(request.args.get("url"), {}).get("runs", [])[::-1]


@app.get("/api/gone")
def link_gone():
    """Songs that left this link, newest first."""
    gone = load(STATUS, {}).get(request.args.get("url"), {}).get("gone", {})
    return sorted(({"id": i, **g} for i, g in gone.items()), key=lambda g: -g["at"])


@app.get("/api/failed")
def failed_tracks():
    return [dict(zip(("url", "kind", "reason"), (u, *why(failure(v)[0])))) for u, v in load(FAILED, {}).items()]


@app.get("/api/groups")
def groups():
    name = lambda url: url.split("/")[3]
    out = [{"name": f"Liked by {name(u)}", "ids": ids} for u, ids in likes_by_account().items()]
    for key, pl in load(LISTS, {}).items():
        url = pl.get("url") or (f"https://soundcloud.com/{key[7:]}/tracks" if key.startswith("artist-") else None)
        out.append({"name": pl["title"], "ids": pl["ids"], **({"url": url} if url else {})})
    # artist and playlist links have a group above already
    status = current_status()
    named = {x["url"]: x["name"] for x in config()["links"] if x["name"]}
    for group in out:
        group["name"] = named.get(group.get("url"), group["name"])
    return out + [{"name": "Link: " + (x["name"] or name(x["url"])), "url": x["url"], "ids": list(status[x["url"]]["tracks"])}
                  for x in config()["links"] if x["url"].endswith("/likes") and "tracks" in status.get(x["url"], {})]


def version_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v))


@app.get("/api/ytdlp")
def ytdlp_version():
    current = subprocess.run(["yt-dlp", "--version"], capture_output=True, text=True).stdout.strip()
    try:
        with urllib.request.urlopen("https://pypi.org/pypi/yt-dlp/json", timeout=15) as r:
            latest = json.load(r)["info"]["version"]
    except Exception:
        return {"error": "Couldn't reach PyPI to check."}, 502
    return {"current": current, "latest": latest, "outdated": version_tuple(latest) > version_tuple(current)}


@app.post("/api/ytdlp")
def ytdlp_update():
    request.get_json()
    if not lock.acquire(blocking=False):  # never swap yt-dlp under a running download
        return {"error": "Wait for the current download to finish."}, 409
    try:
        # --user goes to PYTHONUSERBASE in /data, which survives redeploys
        r = subprocess.run(["pip", "install", "--user", "--upgrade", "--no-cache-dir", "yt-dlp[default,curl-cffi]"],
                           capture_output=True, text=True, timeout=600)
    finally:
        lock.release()
    if r.returncode:
        log(r.stderr[-1000:])
        return {"error": "Update failed. See the log."}, 502
    return {}


@app.get("/music/<path:name>")
def music(name):
    if name.endswith((".json", ".m3u8")):
        abort(404)
    return send_from_directory(MUSIC, name, as_attachment="dl" in request.args)


# JSON-only POSTs: a cross-site form can't send them
def clean_link(item):
    """Validate one link's settings from the browser; raises ValueError with a message."""
    try:
        url = tidy(item["url"])
    except (KeyError, TypeError, AttributeError):
        url = ""
    try:
        # decided here: a share link only shows it is a playlist once opened
        artist = item.get("artist", url.endswith("/tracks")) and "/sets/" not in url  # no flag: keep it as it is
        url = likes_url(url).removesuffix("likes") + "tracks" if artist else link(url)
    except ValueError:
        raise ValueError(f"{url[:80]} isn't a profile or playlist link. Single songs can't be added.")
    c = {**DEFAULTS, **{k: item[k] for k in DEFAULTS if k in item}, "url": url}
    if c["format"] not in FORMATS or c["hours"] not in HOURS:
        raise ValueError("Unknown format or interval.")
    if type(c["max_minutes"]) is not int or not 0 <= c["max_minutes"] <= 1000:
        raise ValueError("Length limit must be 0 to 1000 minutes.")
    if not isinstance(c["sources"], list) or not c["sources"] or not all(x in SOURCES for x in c["sources"]):
        raise ValueError("Pick at least one thing to save.")
    c["original"] = c["original"] is True
    c["name"] = str(c["name"]).strip()[:60]  # only a label on the page; folders keep the SoundCloud name
    return c


@app.post("/api/settings")
def settings():
    body = request.get_json()
    try:
        links = {}
        for x in map(clean_link, body.get("links") or []):
            links.setdefault(x["url"], x)  # re-adding a link must not replace its settings
        links = list(links.values())
    except ValueError as e:
        return {"error": str(e)}, 400
    if not links:
        return {"error": "Add at least one link."}, 400
    hook = str(body.get("notify", "")).strip()
    if hook and not hook.startswith(("https://", "http://")):
        return {"error": "Notification link must start with https://"}, 400
    before = config()["links"]
    bare = lambda x: {k: v for k, v in x.items() if k != "name"}  # renaming must not restart a check
    same = [x["url"] for x in before if bare(x) in map(bare, links)]
    LIKES.write_text(json.dumps(likes_by_account()))  # convert the old format before links change
    was = config()["safe_names"]
    safe = body.get("safe_names", was) is True
    CONFIG.write_text(json.dumps({"links": links, "notify": hook, "safe_names": safe}))
    # just switched on: rename now, unless a check is running (it renames when it ends)
    if safe and not was and lock.acquire(blocking=False):
        try:
            make_names_safe()
            write_playlists()
        finally:
            lock.release()
    wake.set()  # a newly added alert link gets any pending token alert
    # only new or edited links are due again
    state["checked"] = {u: t for u, t in state["checked"].items() if u in same}
    if len(same) < len(before):  # edited or removed: stop the running check, the scheduler starts it over
        restart.set()
        if current and current.poll() is None:
            current.terminate()
    return {}


@app.post("/api/sync")
def check_now():
    url, links = request.get_json().get("url"), [x["url"] for x in config()["links"]]
    if url is not None and url not in links:
        return {"error": "Unknown link."}, 400
    # due: the scheduler runs these, after any current check
    state["checked"] = {**state["checked"], **dict.fromkeys(links if url is None else [url], 0)}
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


@app.post("/api/originals")
def originals_start():
    request.get_json()
    if not token_works():
        return {"error": "Your SoundCloud sign-in isn't working. Put in a new token first."}, 400
    if state["running"]:
        return {"error": "Wait for the current download to finish."}, 409
    threading.Thread(target=originals, daemon=True).start()
    return {}


def schedule():
    while True:
        due = [x["url"] for x in config()["links"] if time.time() >= next_check(x)]
        if due:
            sync(due)
        time.sleep(5)


if __name__ == "__main__":
    DATA.mkdir(parents=True, exist_ok=True)
    # a restart shouldn't recheck every link at once
    state["checked"] = {u: e["runs"][-1]["at"] for u, e in load(STATUS, {}).items() if e.get("runs")}
    threading.Thread(target=schedule, daemon=True).start()
    threading.Thread(target=watch_token, daemon=True).start()  # not in schedule(): a long check blocks that
    app.run(host="0.0.0.0", port=8000, threaded=True)
