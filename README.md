# <img src="icon.svg" width="40" alt=""> sound-non-cloud

Keeps a local copy of your SoundCloud likes, playlists and reposts, so songs survive when artists remove them.

![Library with covers of saved songs](docs/library.png)
![Links, each with its saved count and status](docs/links.png)
<p align="center"><img src="docs/phone.png" width="520" alt="Library and Links on a phone, in dark mode"></p>

Screenshots use made-up sample data.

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
    mkdir -p data <music folder>      # set the folder in compose.yaml (and backup.sh)
    docker compose up -d --build      # change the bind address in compose.yaml for your host

Open port 3205, paste links (accounts and playlists, or artists for all their uploads), save. One folder per link. There is no login: keep it on a private network.

- `SC_TOKEN` in `.env`: your `oauth_token` cookie, for private and Go+ tracks. Treat it like a password.
- `backup.sh`: tar + rclone upload, 90-day retention. Cron: `30 4 1,15 * *`
- Jellyfin: add the music folder as a Music library.
- Navidrome: mount the music folder read-only as its music folder. Songs have title, artist, album and cover tags; the `.m3u8` playlists are imported (needs an admin user).
- Tests run during the image build (`test_app.py`).

For personal archiving. Respect artists' rights and SoundCloud's terms.
