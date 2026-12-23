# 0.3.0-rc5

- Fix EXDEV startup failure during spool migration; no directory rename or deletion.
- Copy legacy files without overwriting existing persistent data and set astspooldir directly.
- Prevent reimport of deleted voicemail after successful migration; respect custom spool paths.
- Match AVA recording path to Asterisk spool location.
- Add spool migration regression tests; full container boot and calls still need validation.

# 0.3.0-rc4

- Handle incomplete first installation with valid existing secrets.
- Recover recognizable legacy PBX JSON and legacy root-level files.
- Add opt-in one-time PBX initialization with private archive for unrecoverable prior installations.
- Keep valid configurations and credentials; do not silently reset existing PBX state.

# 0.3.0-rc3

- Build bundled PJPROJECT and other third-party libraries serially, then bound Asterisk/chan_dongle builds to two jobs by default.
- Enable NOISY_BUILD to expose the actual compiler error and print resource/cgroup diagnostics on third-party failure.
- Stop masking configure and menuselect failures.
- Retain the same PBX, AVA integration, persistent configuration and add-on slug.
- Candidate mitigation: the original compiler error was hidden; full build validation is pending.

# 0.3.0-rc2

- Fix Asterisk 22.11.0 source download: use official permanent releases archive, with a fallback mirror verified against the existing SHA256.
- Fix standalone source-package download as well.
- Keep existing PBX configuration, AVA integration and add-on slug unchanged.
- Release candidate: full image build and live call validation pending.
