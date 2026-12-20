# Changelog

## 0.2.1

- Updated TV App links to `helv-io/playlist-tv` (Android TV) and official `rorygallagher2024/glasshouse` (LG webOS).

## 0.2.0

- Renamed App and repository to **Camera Channels** (`camera_channels`).

## 0.1.0

- Initial release.
- Dynamic `/cameras.m3u` playlist with fresh Home Assistant HLS stream tokens and signed camera logos on every request.
- Built-in MJPEG relay (`/mjpeg/<id>.mjpeg`) and custom stream URL channels with optional Home Assistant camera logos.
- Web UI via Ingress with searchable camera picker, live thumbnails, drag-and-drop reordering, live M3U preview, and links to companion TV apps.
- Automatic Local network URL resolution with port stripping for App URLs.
