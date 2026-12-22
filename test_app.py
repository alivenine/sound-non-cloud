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
app.start_sync = lambda: None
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
app.restart.clear()
app.record("https://soundcloud.com/a/fine", "old error")
app.subprocess.Popen = Fake
app.download([], app.DEFAULTS, "x")
assert app.failed_tracks() == [{"url": "https://soundcloud.com/a/drm", "reason": "Copy-protected (DRM) by SoundCloud"}]
print("ok")
