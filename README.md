# sound-non-cloud

Keeps a local copy of your SoundCloud likes, playlists and reposts, so songs survive when artists remove them.

## Features
- Accounts (likes, playlists, reposts), single playlists, or every upload of an artist
- Per-link settings: format, original file, length limit, check interval
- One folder per link; each song is stored once, with tags and cover art
- Status of each link: counts, live progress, past checks, problems; filter and search for many links
- Player with grid/list view and pages; marks songs that are no longer on SoundCloud
- Notifications (Discord or ntfy), YouTube search for lost songs, list of tracks that couldn't be saved
- One-click yt-dlp update

DRM-protected tracks can't be saved.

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
