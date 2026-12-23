# AgentDesk FX Android (test APK)

Native Android companion, minimum Android 6 (API 23). The app's local demo only checks the form; it never contacts an account and is not an AI response. Enter a chosen provider, profile, exact model, reasoning level and text; copy the generated Linux command. Base64 is transport quoting, **not encryption**; the clipboard contains recoverable prompt text. A copied command sends a real request only if run on your authorized Linux machine. Install the CLI as described in [ACCOUNT_FX.md](ACCOUNT_FX.md).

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
Only exact owner-configured routes are exposed. A configured allowlist is not a provider availability guarantee. Sender uses the existing account-based ChatGPT / Gemini OAuth backend; billing and account checks still apply. The private server persists idempotency receipts before dispatch; unknown result returns an error and does not retry. Do not issue a new send to recover an unknown outcome without checking history. Receipt database contains reply text in the private 0700 state directory; do not share it. No arbitrary shell or file endpoint. No account credentials are transferred to the phone.

## Verification
GitHub Actions uses Android SDK/API 35, compiles Java and DEX, signs a test APK and checks alignment, manifest, launcher activity and signature. Offline Python tests and Java command/HTTPS rejection tests do not send real requests. This is a test build, not a Play Store production release. The debug certificate is newly created in each CI run; updating an existing install may require uninstalling the old test app. No physical-phone or live-account test is claimed.
