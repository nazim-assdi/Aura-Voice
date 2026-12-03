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


## Professional voice training and production tools

- `POST /api/v1/production/voices/pro-clones` starts a Cartesia dataset/fine-tune enrollment. It accepts 1-10 PCM WAV files, checks a combined duration of at least 1,800 seconds, requires a permission attestation and stores only a SHA-256 fingerprint/provider job IDs in Aura. Source audio is uploaded to Cartesia.
- `GET /api/v1/production/voices/pro-clones` lists the caller's jobs; `GET /{enrollment_id}` refreshes Cartesia training state and registers a completed voice as an owner-scoped private voice; `DELETE /{enrollment_id}` requests provider-side deletion.
- `POST /api/v1/production/elevenlabs/tts` uses provider-native stability, similarity/clarity, style and speed. Pitch is applied afterwards with FFmpeg and is real audio post-processing, not a Cartesia voice setting.
- `POST /api/v1/production/sound-effects` uses ElevenLabs Sound Effects v3; `POST /api/v1/production/audio/noise-removal` uses ElevenLabs Audio Isolation and requires a separate permission confirmation.
- `POST /api/v1/production/lipsync` sends MP4 and WAV/MP3 assets to Sync Labs and returns an asynchronous owner-scoped job; `GET /api/v1/production/lipsync/{job_id}` polls render status/output URL.
- Cartesia TTS `emphasis_phrases` inserts supported volume tags around selected phrases. It does not alter pitch or phoneme stress.
- The browser multi-track timeline is local-only: three video lanes and three audio lanes, clip move/trim/split, opacity, mute/gain, preview and WebM export. It does not yet persist projects, export MP4 or include full transitions/keyframes/subtitle workflows.

Optional provider secrets are `AURA_ELEVENLABS_API_KEY` and `AURA_SYNC_API_KEY`. Do not expose them in Flutter, JS or web builds.
