# AgentDesk FX Android (test APK)

Native Android companion, version 0.2.0, minimum Android 6 (API 23). The dashboard separates configured profiles from the gateway's local authorization status. It displays the owner-configured name, provider, allowed models and reasoning levels. No account is considered connected just because it has a name; provider reachability is not verified by refreshing this list. The app's local demo only checks the form; it never contacts an account and is not an AI response. Enter a chosen provider, profile, exact model, reasoning level and text; copy the generated Linux command. Base64 is transport quoting, **not encryption**; the clipboard contains recoverable prompt text. A copied command sends a real request only if run on your authorized Linux machine. Install the CLI as described in [ACCOUNT_FX.md](ACCOUNT_FX.md).

## Optional private gateway on your own Linux
```sh
python3 -m agentdesk.mobile_bridge
# or python3 agentdesk.pyz mobile-bridge
```
Binds only to localhost:8790. Default fixture mode cannot contact AI accounts. Pairing token is newly generated, private, in ~/.agentdesk-mobile/pairing-token (not a ChatGPT/Gemini key). An authenticated, private TLS reverse proxy operated by the owner must set upstream Host to 127.0.0.1:8790. Enter its HTTPS origin and pairing token in the mobile client. Do not expose the bridge through a public quick tunnel or share the pairing token. Client never stores the token or auto-retries a failed send. Responses from the owner bridge are shown as JSON.

Real operation must be explicitly enabled by the Linux owner after official FX login:
```sh
python3 -m agentdesk.mobile_bridge --allow-live --route chatgpt:YOUR_PROFILE:EXACT_MODEL:default
```
Optional display names (not necessarily provider-verified identities) are configured locally; repeat `--profile-name` for each routed profile:
```sh
python3 -m agentdesk.mobile_bridge --allow-live \
  --route chatgpt:YOUR_PROFILE:EXACT_MODEL:default \
  --profile-name 'chatgpt:YOUR_PROFILE:My ChatGPT account'
```
Select Refresh/Connect in the Android dashboard after entering the authenticated HTTPS origin and pairing token. Only explicitly configured routes are listed. No provider credentials or real names belong in the repository. The `connected` flag means usable-looking local authorization material is present, not that a model is available or a remote session is online. `verified_live` is always false for inventory; the list operation never sends a prompt, renews a token, or contacts a provider. A configured allowlist is not a provider availability guarantee. Sender uses the existing account-based ChatGPT / Gemini OAuth backend; billing and account checks still apply. The private server persists idempotency receipts before dispatch; unknown result returns an error and does not retry. Do not issue a new send to recover an unknown outcome without checking history. Receipt database contains reply text in the private 0700 state directory; do not share it. No arbitrary shell or file endpoint. No account credentials are transferred to the phone.

## Verification
GitHub Actions uses Android SDK/API 35, compiles Java and DEX, signs a test APK and checks alignment, manifest, launcher activity and signature. Offline Python tests and Java command/HTTPS/catalog tests do not send real requests. An independent emulator job attempts an Android 15 offline UI smoke test and uploads actual screenshots when available; the signed app is uploaded by the build job before that job starts. This is a test build, not a Play Store production release. The debug certificate is newly created in each CI run; updating an existing install may require uninstalling the old test app. No physical-phone or live-account test is claimed.
