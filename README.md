# Camera Channels

Home Assistant App that turns Home Assistant `camera.*` entities and custom stream URLs into a dynamic M3U playlist with fresh HLS tokens and signed camera logos on every request.

## Install

[![Add Repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fhelv-io%2Fha-camera-channels)

1. Add `https://github.com/helv-io/ha-camera-channels` under **Settings → Apps → App Store → ⋮ → Repositories**.
2. Install **Camera Channels** and start it.
3. Open the App's **Web UI** to add and order your cameras.

## Playlist URL

| Endpoint | Description |
| --- | --- |
| `http://<home-assistant>:8096/cameras.m3u` | Dynamic M3U playlist (fresh HLS tokens + signed logos) |
| `http://<home-assistant>:8096/mjpeg/<id>.mjpeg` | Signed MJPEG stream relay for MJPEG-mode channels |

Playlist and relay URLs default to Home Assistant's Local network URL (any port such as `:8123` is ignored when building the App's `:8096` URL), falling back to the host's LAN address. Set `public_host` to override.

## Channel Modes

- **HLS** — Requests a fresh Home Assistant `camera/stream` HLS URL on every playlist fetch so TV players survive token rotation.
- **MJPEG** — Relays Home Assistant's `camera_proxy_stream` through `/mjpeg/<id>.mjpeg` for players or cameras that do not play HLS.
- **Custom URL** — Emits any external or local stream URL (such as an overlay stream) with an optional Home Assistant camera entity for `tvg-logo`.

## Options

| Option | Default | Description |
| --- | --- | --- |
| `public_host` | `""` | Host override for App URLs (port ignored) |
| `ha_base_url` | `""` | Override base URL for Home Assistant HLS and logo links |
| `default_group` | `"Cameras"` | Default `group-title` for channels |

Channels and settings can also be managed directly in the Web UI.

## TV Apps

Pair this App with a TV player that refetches the M3U on tune:

- **Android TV** — [Playlist TV (helv-io/playlist-tv)](https://github.com/helv-io/playlist-tv)
- **LG webOS** — [Glasshouse Home Screen (rorygallagher2024/glasshouse)](https://github.com/rorygallagher2024/glasshouse)

## License

MIT
