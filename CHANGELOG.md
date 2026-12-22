# Changelog

## December 22, 2026

- Smooth artwork: all nine stations for both agents, the shared room, the question signs, the doorbell and the package. The pixel versions stay as a fallback.
- Eight new break stories, by time of day and weather. Tea and chess are still in the rotation.
- Buttons: play/pause opens the chat on screen, and the joystick flips through chats and breaks. They stay media keys while the Mac plays sound.
- Uploads are about three times faster, with one slower retry if the speaker doesn't confirm.
- Friday is read from Hermes Agent as well as Codex Desktop, and open command approvals show as "APPROVE?".
- `service.py stop` waits for the watcher to exit, so a start right after it works.

## December 11, 2026

- Restrict notice/weather listeners to explicit interfaces and caller IPs (loopback-only by default), with optional bearer-token access for other callers and boundary/scene tests. Thanks to Reddit u/Legitimate-Tax-8922 for identifying the overbroad CGNAT trust.
