# Aura Voice backend voice-production routes

This branch exposes the following authenticated Cartesia integrations:

- `GET /api/v1/voices/clones`, `POST /api/v1/voices/clone`, `DELETE /api/v1/voices/clones/{profile_id}`: private owner-scoped instant voice clones.
- `POST /api/v1/speech/voice-changer`: converts an uploaded source recording to a public Cartesia voice or the caller's own private clone.
- `GET/POST/PATCH/DELETE /api/v1/voices/pronunciation-dictionaries`: owner-scoped Cartesia dictionaries. Supply the local dictionary ID in TTS's `pronunciation_dict_id`.
- `POST /api/v1/speech/watermark/detect`: checks for a supported Cartesia watermark; it does not detect every synthetic-audio provider.
- `POST /api/v1/speech/generate`: supports the existing Sonic speed, volume, emotion and pronunciation-dictionary settings.
- `POST /api/v1/realtime/token`: mints a short-lived Cartesia TTS/STT token for WebSocket clients.

All provider requests are made by the backend using the server-side `AURA_CARTESIA_API_KEY`. Do not place that secret in Flutter, browser JavaScript or build-time public variables.

## Safety and data handling

Clone and voice-change uploads require explicit permission attestation. Aura retains only a SHA-256 fingerprint and consent audit record for these requests, not the uploaded source recording. Private Cartesia clones are mapped to the creating Aura account; another account cannot list or use them. Account deletion removes the Aura metadata and requests a provider-side deletion for cloned voices in the normal revocation flow.

The default feature quotas are 2 clone requests, 10 voice conversions, 20 watermark checks and 20 dictionary writes per account per UTC day. They are separate from the Cartesia account's own limits and credits.
