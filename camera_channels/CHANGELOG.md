# Changelog

## 0.3.0

- Added live MPEG-TS remux endpoint (`/stream/<id>.ts`, zero-transcode `ffmpeg -c copy`) and MPEG-TS playlist (`/cameras-ts.m3u` / `/cameras.m3u?format=ts`) for webOS Glasshouse (`mpegts.js` MSE playback) and other MPEG-TS IPTV players.
- Automatically rewrites custom go2rtc `/api/stream.m3u8` URLs to `/api/stream.ts` in MPEG-TS playlists.

## 0.2.2

- Serve HLS channels via stable `/stream/<id>.m3u8` redirects that mint a fresh Home Assistant HLS token on every tune, fixing playback in IPTV players that cache M3U URLs.

## 0.2.1

- Updated TV App links to `helv-io/playlist-tv` (Android TV) and official `rorygallagher2024/glasshouse` (LG webOS).

## 0.2.0

- Renamed App and repository to **Camera Channels** (`camera_channels`).

## 0.1.0

- Initial release.
