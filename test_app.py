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
def gone(u): raise RuntimeError("ERROR: [soundcloud:set] mix: HTTP Error 404")
app.flat = gone
app.sync()
app.sync()
row = app.link_status()[0]
assert row["problem"].startswith("Failed 2 checks") and "404" in row["problem"] and row["counts"]["saved"] == 1, row
assert len(c.get("/api/runs?url=" + url).json) == 4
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
print("ok")
