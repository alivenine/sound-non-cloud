import json, os, tempfile
os.environ["DATA"] = tempfile.mkdtemp()
import app

assert app.likes_url("https://m.soundcloud.com/bob/?x=1") == "https://soundcloud.com/bob/likes"
for bad in ("http://evil.com/a", "https://soundcloud.com/", "https://soundcloud.com/a/b", "--exec x"):
    try:
        app.likes_url(bad)
        raise AssertionError(bad)
    except ValueError:
        pass
app.MUSIC.mkdir()
for n in ("1", "2"):
    (app.MUSIC / f"a [{n}].info.json").write_text(json.dumps({"id": n, "title": n}))
    (app.MUSIC / f"a [{n}].m4a").write_bytes(b"0123456789")
app.LIKES.write_text('["1"]')
assert {t["title"]: t["gone"] for t in app.library()} == {"1": False, "2": True}
c = app.app.test_client()
assert c.get("/music/a [1].m4a", headers={"Range": "bytes=2-3"}).data == b"23"
assert c.get("/music/a [1].info.json").status_code == 404
assert c.get("/music/../likes.json").status_code == 404
assert c.post("/api/sync", data={"url": "x"}).status_code == 415
(app.DATA / "done.txt").write_text("soundcloud 1\n")
assert app.pending([{"id": "1"}, {"id": "2"}]) == [{"id": "2"}]
assert "-x" not in app.format_args(app.DEFAULTS)
assert "mp3" in app.format_args({"format": "mp3", "original": False})
url = "https://soundcloud.com/bob"
good = {"links": [{"url": url, "format": "mp3", "max_minutes": 0},
                  {"url": "https://soundcloud.com/amy", "artist": True, "hours": 24},
                  {"url": "https://soundcloud.com/amy/sets/mix"}]}
assert c.post("/api/settings", json=good).status_code == 200
saved = app.config()["links"]
assert [x["url"] for x in saved] == [url + "/likes", "https://soundcloud.com/amy/tracks", "https://soundcloud.com/amy/sets/mix"]
assert (saved[0]["format"], saved[0]["max_minutes"], saved[1]["format"], saved[1]["hours"]) == ("mp3", 0, "original", 24)
for bad in ({"url": "https://evil.com/x"}, {"url": url, "format": "exe"}, {"url": url, "hours": 0},
            {"url": url, "max_minutes": -1}, {"url": url, "sources": []}):
    assert c.post("/api/settings", json={"links": [bad]}).status_code == 400, bad
assert c.post("/api/settings", json={"links": []}).status_code == 400
assert c.post("/api/settings", json={**good, "notify": "file:///etc/passwd"}).status_code == 400
assert c.post("/api/sync", data={"url": "x"}).status_code == 415
assert c.post("/api/ytdlp", data="x").status_code == 415
assert c.post("/api/rescue", json={"id": "--exec=rm"}).status_code == 400
assert app.version_tuple("2026.12.01") == app.version_tuple("2026.12.1")
assert app.likes_url(url + "/reposts") == url + "/likes"

r = c.get("/api/tracks", headers={"Accept-Encoding": "gzip"})
assert r.headers["Content-Encoding"] == "gzip"
assert c.get("/api/tracks", headers={"If-None-Match": r.headers["ETag"]}).status_code == 304

assert app.tidy("m.soundcloud.com/bob?ref=clipboard&utm_source=x") == "https://soundcloud.com/bob"
assert app.tidy("https://www.soundcloud.com/bob/sets/mix?si=1#t") == "https://soundcloud.com/bob/sets/mix"
import io
real = app.urllib.request.urlopen
class Redirect(io.BytesIO):
    def geturl(self): return "https://m.soundcloud.com/amy?utm_campaign=social_sharing"
app.urllib.request.urlopen = lambda *a, **k: Redirect()
assert app.clean_link({"url": "https://on.soundcloud.com/abc", "artist": True})["url"] == "https://soundcloud.com/amy/tracks"
class Mix(io.BytesIO):
    def geturl(self): return "https://m.soundcloud.com/amy/sets/mix?si=1"
app.urllib.request.urlopen = lambda *a, **k: Mix()
assert app.clean_link({"url": "https://on.soundcloud.com/abc", "artist": True})["url"] == "https://soundcloud.com/amy/sets/mix"
app.urllib.request.urlopen = real
first = app.config()["links"][0]
again = {"url": first["url"], "artist": first["url"].endswith("/tracks"), "name": "other", "format": "opus"}
sent = [{**x, "artist": x["url"].endswith("/tracks")} for x in app.config()["links"]] + [again]
assert c.post("/api/settings", json={"links": sent}).status_code == 200
assert app.config()["links"][0] == first

app.restart.clear()
named = [{**x, "artist": x["url"].endswith("/tracks"), "name": "  My label " + "x" * 80} for x in app.config()["links"]]
assert c.post("/api/settings", json={"links": named}).status_code == 200
assert app.config()["links"][0]["name"].startswith("My label") and len(app.config()["links"][0]["name"]) == 60
assert not app.restart.is_set()  # a rename alone leaves a running check be

# settings saved by the first version still load, with their options
app.CONFIG.write_text(json.dumps({"url": url + "/likes", "format": "m4a", "max_minutes": 15}))
old = app.config()["links"]
assert old[0]["url"] == url + "/likes" and old[0]["format"] == "m4a" and old[0]["max_minutes"] == 15
app.LIKES.write_text('["1"]')
assert app.likes_by_account() == {url + "/likes": ["1"]}
assert app.groups()[0] == {"name": "Liked by bob", "ids": ["1"]}

assert app.safe_name("../../x") == "_.._x" and app.safe_name("เพลงที่ชอบ") == "เพลงที่ชอบ"
app.SKIPPED.write_text('{"2": 1500}')
(app.DATA / "done.txt").write_text("soundcloud 1\n")
assert app.pending([{"id": "1"}, {"id": "2"}]) == [{"id": "2"}]
assert app.pending([{"id": "2"}], 20) == [] and app.pending([{"id": "2"}], 30)
app.LISTS.write_text('{"9": {"url": "u", "title": "../mix", "ids": ["2"]}}')
assert not any(t["gone"] for t in app.library())  # still in a playlist
app.write_playlists()
assert (app.MUSIC / "_mix [9].m3u8").read_text() == "#EXTM3U\na [2].m4a\n"
app.organize({"1": "bob"})
assert [t["file"] for t in app.library() if t["id"] == "1"] == ["bob/a [1].m4a"]
assert (app.MUSIC / "bob" / "a [1].info.json").exists()
assert c.get("/music/bob%2Fa%20%5B1%5D.m4a").status_code == 200
assert c.get("/music/bob/a%20%5B1%5D.info.json").status_code == 404
assert c.get("/icon.svg").status_code == 200
app.state["running"], app.state["checked"] = True, {url + "/likes": 9e9}
assert c.post("/api/settings", json=good).status_code == 200
assert app.restart.is_set() and app.state["checked"] == {}
class Fake:
    def __init__(self, *a, **k):
        self.stdout = ["[soundcloud] Extracting URL: https://soundcloud.com/a/drm\n",
                       "ERROR: [soundcloud] 123: This video is DRM protected\n",
                       "[soundcloud] Extracting URL: https://soundcloud.com/a/fine\n"]
    def wait(self): pass
    def terminate(self): pass
    def poll(self): return 0
app.restart.clear()
app.record("https://soundcloud.com/a/fine", "old error")
app.subprocess.Popen = Fake
app.download([], app.DEFAULTS, "x")
assert app.failed_tracks() == [{"url": "https://soundcloud.com/a/drm", "kind": "drm", "reason": "Copy-protected (DRM) by SoundCloud"}]
# per-link status: counts, history, removals and errors
url = "https://soundcloud.com/amy/sets/mix"
app.CONFIG.write_text(json.dumps({"links": [{"url": url}]}))
track = lambda i: {"id": i, "url": "https://soundcloud.com/a/" + i}
entries = [track("1"), track("8"), track("9")]
app.flat = lambda u: {"id": 5, "title": "mix", "entries": entries}
real_download = app.download
app.download = lambda *a: app.record("https://soundcloud.com/a/8", "Requested format is not available")
app.restart.clear()
app.state["running"] = False
app.sync()
# a preview-only song isn't retried right away, and another URL for it is still recognised
tried = []
app.download = lambda urls, *a: tried.extend(urls)
app.sync()
assert tried == ["https://soundcloud.com/a/9"], tried
entries = [track("1"), {"id": "8", "url": "https://api-v2.soundcloud.com/tracks/8"}, track("9")]
app.record("https://soundcloud.com/a/9", "boom")
row = app.link_status()[0]
assert (row["counts"]["saved"], row["counts"]["preview"], row["counts"]["waiting"]) == (1, 1, 0) and row["counts"]["other"] == 1, row
entries = [track("1"), track("8")]
app.sync()
assert app.current_status()[url]["runs"][-1]["removed"] == 1
gone_now = c.get("/api/gone?url=" + url).json
assert len(gone_now) == 1 and gone_now[0]["at"] and gone_now[0]["id"] not in ("1", "8"), gone_now
back, entries = gone_now[0]["id"], entries + [track(gone_now[0]["id"])]
app.sync()
assert c.get("/api/gone?url=" + url).json == []  # it came back
entries = [track("1"), track("8")]
app.sync()
assert [g["id"] for g in c.get("/api/gone?url=" + url).json] == [back]
def gone(u): raise RuntimeError("ERROR: [soundcloud:set] mix: HTTP Error 404")
app.flat = gone
app.sync()
app.sync()
row = app.link_status()[0]
assert row["problem"].startswith("Failed 2 checks") and "404" in row["problem"] and row["counts"]["saved"] == 1, row
assert len(c.get("/api/runs?url=" + url).json) == 6
app.FAILED.write_text('{"u": "old style reason"}')
assert app.failed_tracks() == [{"url": "u", "kind": "other", "reason": "old style reason"}]
assert c.post("/api/sync", json={"url": "https://soundcloud.com/nobody"}).status_code == 400
assert c.post("/api/sync", json={"url": url}).status_code == 200
assert app.link_status()[0]["now"] == "Queued"
# editing one link leaves the others' check times alone
app.state["checked"] = {url: 5}
assert c.post("/api/settings", json={"links": [{"url": url}, {"url": "https://soundcloud.com/bob"}]}).status_code == 200
assert app.state["checked"] == {url: 5}
app.restart.clear()
kept = app.config()["links"]
assert c.post("/api/settings", json={"links": kept + [{"url": "https://soundcloud.com/new"}]}).status_code == 200
assert not app.restart.is_set()  # only adding a link leaves a running check alone
assert c.post("/api/settings", json={"links": kept}).status_code == 200
assert app.restart.is_set()
assert c.post("/api/sync", json={}).status_code == 200
assert app.state["checked"] == {url: 0, "https://soundcloud.com/bob/likes": 0}
assert app.plain("PREMIERE\uff1a Mefjus \U0001f525 [1].m4a") == "PREMIERE- Mefjus [1].m4a"
assert app.plain("\u200e - \u0e17\u0e33\u0e43\u0e2b\u0e49 [2].info.json") == "- \u0e17\u0e33\u0e43\u0e2b\u0e49 [2].info.json"
assert app.plain("Bas\u00e9 Nin\u0303o (\ub274\uc9c4\uc2a4) \u30e6\u30cb\u30d0 [3].m4a") == "Base Nino (nyujinseu) \u30e6\u30cb\u30cf [3].m4a"
import re, sys, unicodedata
for ch in map(chr, range(sys.maxunicode + 1)):  # no character may give a name a Mac or PC refuses
    if unicodedata.category(ch) in ("Cn", "Co", "Cs"):  # a million of these, all dropped
        continue
    for new in (app.plain(ch), app.plain(f"a{ch}\u0301b{ch}\u0653 [1].m4a")):
        assert unicodedata.normalize("NFD", new) == unicodedata.normalize("NFC", new) == new, hex(ord(ch))
        assert not re.search(r'[\\/:*?"<>|\x00-\x1f\x7f]|^[ .]|[ .]$', new) and new.isprintable(), hex(ord(ch))
long = [app.plain("\ubf48" * 26 + " - " + "\ubf48" * 40 + f" [2439734526]{x}") for x in (".m4a", ".info.json")]
assert all(len(x.encode()) <= 255 for x in long) and long[0][:-4] == long[1][:-10] and long[0].endswith(" [2439734526].m4a")
assert app.plain("aux") == "_aux" and app.plain("\u0622\u0628 [1].m4a") == "\u0627\u0628 [1].m4a"
for folder in ("Mix\uff1f", "mix-"):
    (app.MUSIC / folder).mkdir()
    (app.MUSIC / folder / f"{folder} [9].m4a").write_bytes(b"x")
assert c.post("/api/settings", json={"links": kept, "safe_names": True}).status_code == 200
assert sorted(p.name for p in app.MUSIC.glob("[Mm]ix-/*")) == ["Mix- [9].m4a", "mix- [9].m4a"]
assert [d.name for d in app.MUSIC.glob("[Mm]ix-")] == ["Mix-"] and app.dirname("MIX-") == "Mix-"
assert c.post("/api/settings", json={"links": kept}).status_code == 200 and app.config()["safe_names"]
(app.MUSIC / ".dot [7].m4a").write_bytes(b"x")
app.make_names_safe()
assert (app.MUSIC / "dot [7].m4a").exists()
assert app.clean_link({"url": "https://soundcloud.com/amy/tracks"})["url"] == "https://soundcloud.com/amy/tracks"
# token monitor: expiry, rejection, one alert each, delivered to a local listener
import base64, http.server, threading, time, types
jwt = lambda exp: "h." + base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=") + ".s"
heard = []
class Hook(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        heard.append(self.rfile.read(int(self.headers["Content-Length"])).decode())
        self.send_response(200)
        self.end_headers()
    def log_message(self, *a):
        pass
server = http.server.HTTPServer(("127.0.0.1", 0), Hook)
threading.Thread(target=server.serve_forever, daemon=True).start()
hook = f"http://127.0.0.1:{server.server_port}/topic"
preview = ["Requested format is not available", time.time()]
app.TOKEN = "2-123-abc"
assert app.token_expiry() is None and app.token_status() == "unknown" and not app.hopeless(preview)
app.TOKEN = jwt(time.time() + 86400)
ran = lambda err, code=0: types.SimpleNamespace(stderr=err, returncode=code)
warn = "WARNING: Provided authorization token is invalid. Continuing as guest"
app.note_signin("https://soundcloud.com/a/likes", ran("Unable to download webpage: timed out\n" + warn))
assert app.token_status() == "unknown"  # a network failure proves nothing
app.note_signin("ytsearch5:x", ran(""))
assert app.token_status() == "unknown"
app.note_signin("https://soundcloud.com/a/likes", ran(""))
assert app.token_status() == "ok"
app.config, real_config = lambda: {"notify": hook, "links": [], "safe_names": False}, app.config
app.note_signin("https://soundcloud.com/a/likes", ran("HTTP Error 400: Bad Request\n" + warn))
assert app.token_status() == "bad" and app.hopeless(preview)
app.check_token()
assert not heard  # expired, but nothing is waiting
app.save_streamed({"1": "original", "never-saved": "original"})
assert app.missed() == 1
app.config = lambda: {"notify": "", "links": [], "safe_names": False}
app.check_token()
assert not app.ALERTS.exists()  # no alert link yet: stays pending
app.config = lambda: {"notify": hook, "links": [], "safe_names": False}
app.state["running"] = True
app.check_token()
assert not heard
app.state["running"] = False
app.check_token()
app.check_token()
assert len(heard) == 1 and "1 song(s)" in heard[0]
assert app.TOKEN not in app.ALERTS.read_text() + heard[0]
app.TOKEN = jwt(1)  # the next token, expired by date
app.signin["rejected"] = False
app.check_token()
app.check_token()
assert app.token_status() == "bad" and app.hopeless(preview) and len(heard) == 2
app.STREAMED.unlink()

# songs saved signed out are remembered, then swapped for the original once signed in
real_popen, real_run = app.subprocess.Popen, app.subprocess.run
out = ["[soundcloud] 71: Downloading original download format info JSON\n",
       "WARNING: [soundcloud] Original download format is only available for registered users.\n",
       "[soundcloud] 72: Downloading hls_aac format info JSON\n"]
app.subprocess.Popen = lambda *a, **k: types.SimpleNamespace(stdout=out, wait=lambda: 0, poll=lambda: 0, terminate=lambda: None)
app.restart.clear()
app.download = real_download
app.download(["u"], {**app.DEFAULTS, "original": False}, "swap")
assert not app.STREAMED.exists()
app.download(["u"], {**app.DEFAULTS, "original": True}, "swap")
assert app.load(app.STREAMED, {}) == {"71": "original"}
app.subprocess.Popen = real_popen
swap = app.MUSIC / "swap"
swap.mkdir()
def saved(i):
    (swap / f"s [{i}].info.json").write_text(json.dumps({"id": i, "title": i, "duration": 100, "webpage_url": "https://soundcloud.com/a/" + i}))
    (swap / f"s [{i}].m4a").write_bytes(b"old")
    os.utime(swap / f"s [{i}].info.json", (1000, 1000))
for i in ("71", "73", "74", "75"):
    saved(i)
length = "100"
def fake_run(cmd, **k):
    if cmd[0] == "ffprobe":
        return types.SimpleNamespace(stdout=length, stderr="", returncode=0)
    assert cmd[cmd.index("-f") + 1] == "download"
    no = "ERROR: [soundcloud] 1: Requested format is not available"
    if cmd[-1].endswith("73"):
        return ran(no, 1)
    if cmd[-1].endswith("74"):
        return ran("WARNING: HTTP Error 500\n" + no, 1)
    tmp = app.DATA / "originals-tmp"
    tmp.mkdir()
    (tmp / "new.flac").write_bytes(b"new")
    (tmp / "new.info.json").write_text(json.dumps({"id": cmd[-1][-2:], "title": "x", "format_id": "download"}))
    return ran("")
app.subprocess.run = fake_run
app.TOKEN = jwt(time.time() + 86400)
app.signin["rejected"] = False
app.save_streamed({"71": "original", "73": "original", "74": "original", "gone": "original"})
app.originals()
assert app.state["result"].startswith("Got 1 originals. 2 not on offer. 1 left"), (app.state["result"], app.state["log"])
assert app.load(app.STREAMED, {}) == {"74": "original"}  # a network error is tried again
assert (swap / "s [71].flac").read_bytes() == b"new" and not (swap / "s [71].m4a").exists()
assert (swap / "s [71].info.json").stat().st_mtime == 1000
assert (swap / "s [73].m4a").exists() and (swap / "s [74].m4a").exists() and not list(swap.glob("*.part"))
length = "30"
song = next(t for t in app.library() if t["id"] == "75")
assert app.fetch_original(song, "original") == "none" and (swap / "s [75].m4a").read_bytes() == b"old"
app.subprocess.run = lambda *a, **k: ran("HTTP Error 400: Bad Request\n" + warn, 1)
app.originals()
assert app.token_status() == "bad" and app.load(app.STREAMED, {}) == {"74": "original"}  # rejected: nothing is lost
app.TOKEN = ""
assert c.post("/api/originals", json={}).status_code == 400
assert c.post("/api/originals", data="x").status_code == 415
app.subprocess.run = real_run
app.TOKEN, app.config = "", real_config
server.shutdown()
print("ok")
