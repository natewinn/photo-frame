# Setup

The Mac mini keeps original photos and serves 4K captioned JPEGs on `127.0.0.1:8787`. Tailscale publishes that port to the tailnet. Home Assistant pulls the JPEGs into `/media/frame`, and Samsung Frame Art Director rotates them on the TV.

The bearer token lives only in local files and in the iPhone shortcut. It is not a command-line argument, and it does not go in the LaunchAgent.

## Mac mini

Clone the repo to `~/photo-frame`. Python 3.9 or newer is enough.

```sh
cd ~/photo-frame
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install .
```

Create the token. `openssl` writes it as the current user, mode `0600`. Copy the same value to Home Assistant and into the shortcut. Do not commit the file.

```sh
mkdir -p ~/.config/photo-frame
umask 077
openssl rand -hex 32 > ~/.config/photo-frame/token
chmod 600 ~/.config/photo-frame/token
```

Defaults, if you do not set the variables:

| Variable | Default |
|---|---|
| `PHOTO_FRAME_PORT` | `8787` |
| `PHOTO_FRAME_TOKEN_FILE` | `~/.config/photo-frame/token` |
| `PHOTO_FRAME_ORIGINALS_DIR` | `~/Pictures/TV Photos` |
| `PHOTO_FRAME_CACHE_DIR` | `~/Library/Caches/frame-photos` |
| `PHOTO_FRAME_FONT` | bundled Outfit Medium |
| `PHOTO_FRAME_MAX_BYTES` | 50 MB |
| `PHOTO_FRAME_RESCAN_INTERVAL` | `3600` seconds (`0` disables the timer) |

Originals stay in Pictures, so Time Machine backs them up. Renders go to `~/Library/Caches`, which Time Machine skips. The geocode cache is `~/Library/Caches/frame-photos/geocode-cache.json`.

Install the LaunchAgent. Replace `REPLACE_HOME` with the home directory, for example `/Users/nate`.

```sh
sed "s|REPLACE_HOME|$HOME|g" deploy/com.winn.photo-frame.plist \
  > ~/Library/LaunchAgents/com.winn.photo-frame.plist
launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/com.winn.photo-frame.plist
launchctl kickstart -k "gui/$(id -u)/com.winn.photo-frame"
```

The process listens on `127.0.0.1` only, so the macOS Application Firewall does not prompt. Publish it on the tailnet:

```sh
tailscale serve --bg --https=8443 http://127.0.0.1:8787
tailscale serve status
```

Check it:

```sh
curl -fsS http://127.0.0.1:8787/healthz
curl -fsS -H "Authorization: Bearer $(cat ~/.config/photo-frame/token)" \
  http://127.0.0.1:8787/manifest.json
```

From a phone on the tailnet, `https://winn-mac-mini.tail528611.ts.net:8443/healthz` should return `{"ok": true}`.

After a code change:

```sh
launchctl bootout "gui/$(id -u)/com.winn.photo-frame"
launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/com.winn.photo-frame.plist
```

Logs: `~/Library/Logs/photo-frame.log`.

Uploads are renamed to `yyyy-mm-dd_slug.ext`. A file you copy into the originals folder keeps its name; the render uses that same stem.

To render a photo you dropped straight into `~/Pictures/TV Photos`:

```sh
curl -fsS -X POST -H "Authorization: Bearer $(cat ~/.config/photo-frame/token)" \
  http://127.0.0.1:8787/rescan
```

Deleting an original removes its render on the next rescan. The TV drops it on the next Home Assistant sync.

Photos are center-cropped to 16:9. A portrait shot keeps the middle and loses equal strips at the top and bottom.

## Home Assistant

Copy `ha/sync_frame_photos.sh` to `/config/photo-frame/sync_frame_photos.sh` and `chmod 755` it. Put the same token in `/config/.photo_frame_token` (File editor or `scp`). The script reads that file. It does not take the token as an argument.

`shell_command` runs inside the Home Assistant container, which has Python 3. The script uses only the standard library.

```yaml
shell_command:
  sync_frame_photos: /config/photo-frame/sync_frame_photos.sh
```

Hourly pull. `mode: single` keeps a slow run from overlapping the next one.

```yaml
automation:
  - alias: Sync Frame photos
    mode: single
    triggers:
      - trigger: time_pattern
        minutes: "0"
    actions:
      - action: shell_command.sync_frame_photos
```

Use `minutes: "/15"` instead if new shots should show up sooner. The Mac renders an upload immediately; the TV waits for this sync.

The script writes `/media/frame/*.jpg` and deletes files in that directory that are no longer in the manifest. It does not walk subfolders. Point it somewhere else with `PHOTO_FRAME_DEST` if you need to:

```yaml
shell_command:
  sync_frame_photos: PHOTO_FRAME_DEST=/media/frame /config/photo-frame/sync_frame_photos.sh
```

`PHOTO_FRAME_URL` defaults to `https://winn-mac-mini.tail528611.ts.net:8443`. `PHOTO_FRAME_TOKEN_FILE` defaults to `/config/.photo_frame_token`.

### Samsung Frame Art Director

Install [Samsung Frame Art Director](https://github.com/janstrm/Home-Assistant-Samsung-Frame-Art-Director-Integration). In its options:

- AI image tagging: **Without AI (local import)**. Family photos then stay on the LAN.
- Image fit: **crop**. These JPEGs are already 3840×2160, so crop does not reframe them.
- Matte: **none**, so the burned-in caption stays in the corner.

Slideshow:

- `select.samsung_frame_slideshow_source`: **Folder**
- `text.samsung_frame_slideshow_filter`: `/media/frame`
- `switch.samsung_frame_slideshow_enabled`: on
- `number.samsung_frame_slideshow_interval`: minutes between photos

Do not sync into `/media/frame/inbox`. Process Inbox moves files into the library, and the next sync would download them again.

To use the library gallery instead of Folder, set `PHOTO_FRAME_DEST=/media/frame/library` and add this after the shell command:

```yaml
- action: samsung_frame_art_director.sync_library
  target:
    entity_id: media_player.samsung_frame
```

Use your Frame's entity id if it is not `media_player.samsung_frame`.

## iPhone shortcut

Both phones need the Tailscale app connected to the tailnet. The shortcut posts the original file. Do not add Resize Image, Convert Image, or Convert to JPEG.

1. Open Shortcuts and tap **+**. Name it **Send to Frame**.
2. Open the shortcut details and turn on **Show in Share Sheet**. Set the share types to **Images**.
3. Add **Get Contents of URL** and set:
   - URL: `https://winn-mac-mini.tail528611.ts.net:8443/upload`
   - Method: **POST**
   - Request Body: **File**
   - File: **Shortcut Input**
   - Headers:
     - `Authorization`: `Bearer ` followed by the token from `~/.config/photo-frame/token`
     - `X-Filename`: **Shortcut Input** → **Name**
4. Leave the body as the shortcut input. That is the raw photo, including EXIF and, for an iPhone HDR JPEG, the gain map.

Optional place name in the filename (the on-screen caption still comes from the date and GPS):

- Add **Ask for Input** (Text) at the top, prompt `Description`.
- Change the URL to `https://winn-mac-mini.tail528611.ts.net:8443/upload?description=` and append the input, URL-encoded.

Share a photo from Photos → **Send to Frame**. The service answers with the saved name, the caption, and the rendered filename.

The token sits in the shortcut. Sharing the shortcut with Jo shares the token, which is what you want for the two phones. Do not post the shortcut publicly.

A raw POST with `X-Filename` or `?description=` also works from `curl`. Multipart form upload is accepted too. `description` may be the `X-Description` header, the query parameter, or a multipart field.

## Captions

- Date and GPS: `Nov 19, 2026 · Flower Mound, TX` (US state abbreviation, or `City, Country` outside the US)
- Date and no GPS, or GPS that cannot be looked up: `Nov 19, 2026`
- No `DateTimeOriginal`: no caption

The line is Outfit Medium, 60px, 100px from the left, baseline 80px above the bottom, with a soft shadow behind the letters only.

## Tests

```sh
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```

## When something fails

- `{"ok": true}` on the mini but not on the phone: Tailscale is down, or `tailscale serve` is not pointed at `http://127.0.0.1:8787`.
- `401`: the shortcut, `/config/.photo_frame_token`, and `~/.config/photo-frame/token` do not match, or the Mac file is not mode `0600` and the service refused to start.
- Upload returns `400`: the body was not a JPEG, MPO, or HEIC/HEIF, or it was empty.
- The TV never shows a new photo: run the automation once by hand, and confirm `/media/frame` contains the JPEG. Art Director's folder filter must be that directory, with the matte off.
