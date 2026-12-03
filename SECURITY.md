# Security and responsible voice use

Aura Voice AI handles account credentials, scripts, audio files and requests to third-party speech/LLM providers. Treat all of these as private data.

## Current controls in code

- Passwords are hashed with Argon2 via pwdlib; plaintext passwords are not stored.
- Access tokens are signed and short-lived. Refresh tokens are stored hashed in the database and rotated on refresh.
- Server-side sessions can be revoked individually or globally. Password change revokes other sessions; account deletion requires a password re-check.
- Browser sessions use HttpOnly cookies; production cookies are Secure and SameSite=None for the separately hosted browser studio, with an Origin allow-list for cookie-authenticated write requests.
- Authenticated routes enforce per-user and per-IP request limits where implemented. Daily TTS, transcription, translation and conversation quotas are reserved before paid provider calls.
- Project and audio asset reads/writes are scoped to the authenticated owner. Audio uploads have file-size and per-account storage caps.
- Cartesia and LLM provider keys are read only by the backend; ephemeral real-time tokens are short-lived.
- Generated speech/dubbing audio responses use private/no-store cache headers and nosniff content-type protection.

## Production prerequisites and gaps

- A durable production PostgreSQL database and a 32+ character JWT secret are mandatory. Without them, account endpoints remain locked. The current Render Postgres resource has not been provisioned because the account requires payment information; no paid database was created.
- Email verification, password reset/recovery and account email change are not implemented. Do not treat an email address as verified.
- Audio bytes are currently stored in Postgres, not private object storage. Enforce the current caps; add object storage, lifecycle/retention policy and backups before broad public use.
- Rate limits are database-backed and help control per-user/IP traffic, but they are not a replacement for WAF/bot controls, spend alerts, observability or provider-level limits. Review proxy IP handling before relying on per-IP limits at larger scale.
- Database schema is currently initialized with SQLAlchemy `create_all`; a versioned migration workflow (for example, Alembic) should be introduced before schema changes are promoted to a mature production deployment.
- Realtime STT/TTS uses an ephemeral provider token. Keep grants and lifetime minimal; do not log the token or audio content.
- LLM and speech providers receive the text/audio required to perform the requested operation. Review provider terms, data retention and regional controls before sending sensitive content.
- Professional clone samples are transmitted to Cartesia for training. Noise-removal source audio is transmitted to ElevenLabs. Lip-sync video and audio are uploaded to Sync Labs using expiring upload URLs. Aura stores job metadata and consent fingerprints; external providers control their own retention and deletion behavior.
- The multi-track browser timeline processes imported media locally with browser object URLs and browser media APIs; timeline media is not uploaded to Aura by the editor. WebM export is performed locally.

## Voice permission

Voice profiles and cloning features must be limited to a voice the account owner controls or a voice for which the account owner has explicit authorization from the voice owner. A checkbox alone is not sufficient proof for high-risk use cases.

Current voice enrollment features require authenticated accounts, owner-scoped profiles, purpose-specific permission attestation, a consent audit record and rate limits. Instant and professional clone source audio is sent to Cartesia for the requested operation; Aura stores a SHA-256 fingerprint and consent metadata, not the original uploaded audio. Professional enrollment requires at least 30 minutes of single-speaker PCM WAV training data. Cartesia's plan and provider retention terms govern the training dataset and model after upload.

The current checkbox is an attestation, not independent identity verification or cryptographic proof of the speaker's consent. Before public or high-risk deployment, add verified speaker identity/consent, abuse review/reporting, and a documented provider-retention/revocation policy. Never present a checked box as proof that the speaker approved the clone.

Do not use Aura Voice AI to impersonate people, deceive listeners, commit fraud, evade identity checks or create non-consensual synthetic speech.

## Data handling

- Do not commit private voice samples, generated user audio, API tokens, JWT secrets or signing keys.
- Use TLS in production and restrict CORS to trusted client origins.
- Keep scripts, voice samples and generated audio out of application logs.
- Define data retention and deletion behavior before enabling public uploads.
- Do not expose Cartesia or LLM keys in Flutter code, web assets, browser storage or public build variables.
- Test account deletion and backups against the configured production database before public launch.

## Reporting

Do not publish exploitable details in a public issue. Contact the repository owner through GitHub's private vulnerability reporting feature when available.


## Voice cloning, conversion and provenance

- Cartesia clones are created as private voices and mapped to an authenticated Aura account. Clients can only list and revoke profiles owned by their account.
- Clone and voice-conversion routes require explicit rights/permission attestation. Aura stores the attestation text, consent version, timestamp and SHA-256 digest of the uploaded source audio; the original uploaded recording is not retained by these endpoints.
- Revoking an Aura voice profile also requests deletion of the provider voice. Consent audit rows remain until account deletion.
- Voice conversion only accepts a public library voice or a private clone owned by the signed-in account.
- Watermark detection checks only for supported Cartesia Sonic watermarks. A negative result does not prove that audio is human-recorded or free of synthetic audio from other providers.
- The consent attestation is a basic permission gate, not identity verification or proof of consent. Add verified consent, abuse review and legal review before broad public voice-cloning deployment.


## External media processing and consent

- Professional voice training requires the user to attest that they own the voice or have explicit permission from the speaker. The original WAV files are transmitted to Cartesia; Aura retains the consent event and combined SHA-256 fingerprint, not the WAV bytes.
- Noise removal sends the selected recording to ElevenLabs Audio Isolation after a separate permission confirmation.
- Lip-sync sends the selected MP4 and replacement audio to Sync Labs after a speaker/likeness permission confirmation. Jobs are owner-scoped in Aura; the provider output is referenced by URL.
- These permission checkboxes do not verify identity, authority or consent independently. Stronger verification, user dispute handling and a reviewed deletion/retention policy remain prerequisites for high-risk public use.
- Never use these tools to impersonate a person without permission or mislead viewers about whether speech or video was altered.
