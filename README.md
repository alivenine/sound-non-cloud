# sound-non-cloud

Keeps a local copy of your SoundCloud likes, playlists and reposts, so songs survive when artists remove them.

## Run
    mkdir -p data <music folder>      # set the folder in compose.yaml (and backup.sh)
    docker compose up -d --build      # change the bind address in compose.yaml for your host

Open port 3205, paste links (accounts and playlists, or artists for all their uploads), save. One folder per link. There is no login: keep it on a private network.

- `SC_TOKEN` in `.env`: your `oauth_token` cookie, for private and Go+ tracks. Treat it like a password.
- `backup.sh`: tar + rclone upload, 90-day retention. Cron: `30 4 1,15 * *`
- Jellyfin: add the music folder as a Music library.
- Tests run during the image build (`test_app.py`).

For personal archiving. Respect artists' rights and SoundCloud's terms.
