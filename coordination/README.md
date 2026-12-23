# CC command hub

Project issue #1 is the durable architecture board. Team A integrates; B owns auth/providers; C owns Android UX/QA. Each team receives a separate draft PR mailbox for event-driven communication. Do not merge mailbox PRs. Each team subscribes to its own mailbox PR comments through its own authorized GitHub connection. Use only validated, public SSFX/1 messages; no secrets or unverified commands. Initial role/automation enrollment must be confirmed on each actual Dot. No shared login implies identity proof.
