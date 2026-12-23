# BC Asterisk + AVA — 0.3.0-rc1
Candidate, not yet qualified for production. Existing add-on slug and name are preserved.
The original AVA Core v7.7.0 is pinned at commit 52778d7748f3356f90a4a8d93b654b01f38c95b4.
The original Admin UI and its Docker socket are deliberately not included.

## Durable configuration
- /config/state and /config/asterisk remain authoritative.
- Critical JSON is saved atomically, fsynced and mirrored privately under
  /data/bc-recovery/current and previous. Missing or invalid critical JSON is
  restored before default initialization; unrecoverable prior state stops startup.
- Missing configuration files are restored before template seeding, without
  overwriting existing files. Other config/state is mirrored every 60 seconds.
- AstDB (default location) and voicemail/spool move under /config/runtime.
- These local copies do not protect against failure of the underlying storage.
  Keep a full HA backup on separate storage. Previously lost data cannot be recovered.

## AVA
Disabled by default. Existing SIP, GSM, HT503, IVR and other routes stay intact.
Select ava_enabled, ava_provider, ava_api_key, greeting and test extension in
the add-on options, restart and inspect the AVA AI tab. API usage is billed
separately. Default test extension *70; optional fallback to an existing
different extension. Do not route incoming calls to the agent until tested.
The engine uses the existing ARI credentials, AudioSocket and an unprivileged
user in the same container. No Docker-in-Docker or Docker socket.
AVA's operator data is under /config/ava. Generated ai-agent.yaml is based on
the selected provider profile. Operator overrides ai-agent.local.yaml remain
untouched. Custom mode uses ai-agent.custom.yaml and an optional provider-env.json
with supported provider variables. Keep credentials private.
Cloud providers use upstream golden profiles. Custom local mode requires
compatible AVA speech services; Wyoming/Piper/Whisper are not drop-in compatible.
Native Wyoming, full upstream Agents UI, inbound route editor, message-taking
and HA notification tools are not yet integrated or validated.

## Acceptance checks
1. Run PR compilation, unit tests and shell syntax tests.
2. Build amd64 and arm64; arm64 AVA is not qualified yet.
3. Restore a backup of the existing PBX into a disposable HA instance.
4. Verify extension passwords, HT503, GSM/SMS/USSD, SIPcord, IVR, wakeup,
   voicemail, WebRTC and HA API; restart and recreate the container twice.
5. Simulate invalid/missing state on the disposable instance, not production.
6. Verify real SIP calls to the AVA test extension, both audio directions,
   interruption, hangup and offline fallback. Test every selected provider.
Do not merge or deploy before these checks succeed.

## Reinstall / interrupted first boot (rc4)
- A lone valid secrets.json with no existing managed PBX configuration is no
  longer treated as proof of a previous PBX. Bootstrap may finish.
- Recover current/previous backup first; recognized legacy PBX JSON with a
  missing routes section is migrated without discarding other keys. Also
  check legacy root-level PBX/secret files.
- If prior PBX evidence exists and no valid pbx.json can be recovered, the
  default remains fail-closed. Restore an older Home Assistant backup if available.
- If you accept recreating missing PBX state, first back up the add-on externally,
  set recovery_initialize_missing: true, start once, then set it back to false.
  Old state and Asterisk configuration files are archived under
  /data/bc-recovery/manual-recovery before initialization. The active generated
  configuration will be rebuilt from the fresh PBX; old SIP extensions will
  not automatically return. Existing valid secrets are retained. The option
  cannot replace missing/corrupt AMI/ARI secrets when previous state exists.

## rc5: mounted spool migration
The original /var/spool/asterisk is no longer renamed or deleted. Existing files are copied only if missing into /config/runtime/spool, then the Asterisk astspooldir setting is changed. A persistent marker prevents copying deleted voicemail back on each reboot. Custom astspooldir values are preserved. AVA's recording path follows the actual configured spool. This also handles partial copies created by rc4.

## rc6 WebGUI
Use Open Web UI in Home Assistant (Ingress), then AVA AI. Save and apply writes /config/ava-control/settings.json (0600) with a previous generation, which takes precedence over HA add-on AVA options. Blank key keeps the stored key for the selected provider. Start/stop/restart only controls AVA, not Asterisk. Applying changes may interrupt active AVA calls. Test with the chosen SIP extension before manually changing inbound routes. Custom mode still needs a compatible manually configured AVA pipeline; native Wyoming, autonomous recados and notifications are not yet integrated. Back up the entire add-on externally.
