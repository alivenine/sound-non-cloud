# <img src="icon.svg" width="40" alt=""> sound-non-cloud

> I kept losing my favorite remixes, mixtapes, and bootlegs—so I built this to keep them all with me.

Keeps a local copy of your SoundCloud likes, playlists and reposts, so songs survive when artists remove them.

![Library with covers of saved songs](docs/library.png)
![Links, each with its saved count and status](docs/links.png)
<p align="center"><img src="docs/phone.png" width="520" alt="Library and Links on a phone, in dark mode"></p>


## Features
- Accounts (likes, playlists, reposts), single playlists, or every upload of an artist
- Per-link settings: format, original file, length limit, check interval
- One folder per link; each song is stored once, with tags and cover art
- Status of each link: counts, live progress, past checks, problems; filter and search for many links
- Player with grid/list view and pages; marks songs that are no longer on SoundCloud
- Notifications (Discord or ntfy), YouTube search for lost songs, list of tracks that couldn't be saved
- One-click yt-dlp update

DRM-protected tracks can't be saved.

## Built with
| Tool | What it does here |
| --- | --- |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) with [curl-cffi](https://github.com/lexiforest/curl_cffi) | Reads SoundCloud and YouTube, downloads the audio |
| [FFmpeg](https://ffmpeg.org) | Converts formats, embeds tags and cover art |
| [Mutagen](https://github.com/quodlibet/mutagen) | Writes cover art into audio files for yt-dlp |
| [Deno](https://deno.com) | Runs the JavaScript yt-dlp needs for YouTube |
| [Python](https://www.python.org) and [Flask](https://flask.palletsprojects.com) | The web server |
| Plain HTML, CSS and JavaScript | The page, with no build step |
| [Docker](https://www.docker.com) | Packaging |

## Run
    cp .env.example .env              # then edit it: folder, address, user id
    mkdir -p data music
    docker compose up -d --build

Open port 3205, paste links (accounts and playlists, or artists for all their uploads), save. One folder per link. There is no login: keep it on a private network.

- `SC_TOKEN` in `.env`: needed to **download the artist's original file** (WAV, FLAC and so on), and for private and Go+ tracks. Without it you get SoundCloud's stream copy, usually M4A or MP3.
  1. Log in at soundcloud.com in a desktop browser.
  2. Open developer tools, then Storage (Firefox) or Application (Chrome), then Cookies.
  3. Copy the value of `oauth_token` into `.env` as `SC_TOKEN=...` and run `docker compose up -d`.

  The token can expire, sometimes after a day. The Activity page shows its state, and with an ntfy link or Discord webhook under Alerts you are told before it expires and when it stops working. Songs saved in the meantime are remembered: put in a new token and press **Get originals**.

  The token gives full access to your account: treat it like a password. Originals need the link's "original file" box ticked and the artist allowing downloads; WAV and AIFF are stored as FLAC (same audio, but it can hold tags and cover art). Songs already saved are not downloaded again.
- `backup.sh`: tar + rclone upload, 90-day retention. Cron: `30 4 1,15 * *`
- Safe file names (Activity page): renames songs so they copy cleanly to a Mac or PC.
- Jellyfin: add the music folder as a Music library.
- Navidrome: mount the music folder read-only as its music folder. Songs have title, artist, album and cover tags; the `.m3u8` playlists are imported (needs an admin user).
- Tests run during the image build (`test_app.py`).

For personal archiving. Respect artists' rights and SoundCloud's terms.
