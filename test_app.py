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
good = {"links": ["https://soundcloud.com/bob", "", "https://soundcloud.com/amy/sets/mix"], "hours": 6, "format": "mp3"}
app.start_sync = lambda: None
assert c.post("/api/settings", json=good).status_code == 200 and app.config()["format"] == "mp3"
assert c.post("/api/settings", json={**good, "format": "exe"}).status_code == 400
assert c.post("/api/settings", json={**good, "hours": 0}).status_code == 400
app.SKIPPED.write_text('{"2": 1500}')
assert app.pending([{"id": "2"}], 20) == [] and app.pending([{"id": "2"}], 30) and app.pending([{"id": "2"}])
assert c.post("/api/settings", json={**good, "max_minutes": -1}).status_code == 400
assert c.post("/api/settings", json={**good, "notify": "file:///etc/passwd"}).status_code == 400
assert c.post("/api/rescue", json={"id": "--exec=rm"}).status_code == 400
assert app.safe_name("../../x") == "_.._x"
app.LISTS.write_text('{"9": {"url": "u", "title": "../mix", "ids": ["2"]}}')
assert not any(t["gone"] for t in app.library())  # still in a playlist
app.write_playlists()
assert (app.MUSIC / "_mix [9].m3u8").read_text() == "#EXTM3U\na [2].m4a\n"
assert c.post("/api/settings", json={**good, "sources": []}).status_code == 400
assert c.post("/api/settings", json={**good, "sources": ["reposts"]}).status_code == 200
assert app.likes_url("https://soundcloud.com/bob/reposts") == "https://soundcloud.com/bob/likes"
assert c.post("/api/settings", json={**good, "links": ["https://evil.com/x"]}).status_code == 400
assert c.post("/api/settings", json={**good, "links": []}).status_code == 400
app.CONFIG.write_text('{"url": "https://soundcloud.com/bob/likes"}')
app.LIKES.write_text('["1"]')
assert app.config()["links"] == ["https://soundcloud.com/bob/likes"]
assert app.likes_by_account() == {"https://soundcloud.com/bob/likes": ["1"]}
assert app.groups()[0] == {"name": "Liked by bob", "ids": ["1"]}
assert app.version_tuple("2026.12.01") == app.version_tuple("2026.12.1")
assert c.post("/api/ytdlp", data="x").status_code == 415
assert app.safe_name("เพลงที่ชอบ") == "เพลงที่ชอบ"
app.organize({"1": "bob"})
assert [t["file"] for t in app.library() if t["id"] == "1"] == ["bob/a [1].m4a"]
assert (app.MUSIC / "bob" / "a [1].info.json").exists()
assert c.get("/music/bob%2Fa%20%5B1%5D.m4a").status_code == 200
assert c.get("/music/bob/a%20%5B1%5D.info.json").status_code == 404
assert c.post("/api/settings", json={**good, "links": [], "artists": ["https://soundcloud.com/amy"]}).status_code == 200
assert app.config()["artists"] == ["https://soundcloud.com/amy/tracks"]
print("ok")
