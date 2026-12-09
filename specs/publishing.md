# Publishing OAuth authorization contract

Status: implementation and regression tests complete; live-provider acceptance remains manual.

## YouTube authorization modes

`POST /api/integrations/youtube/authorize` accepts a strict JSON object containing only `upload` and `manage` booleans. Angular serializes one explicit mode:

| Mode | Request body | Requested scopes |
| --- | --- | --- |
| Read-only | `{}` | `youtube.readonly` |
| Publishing | `{"upload":true}` | `youtube.readonly`, `youtube.upload` |
| Publishing and remote management | `{"upload":true,"manage":true}` | `youtube.readonly`, `youtube.upload`, `youtube.force-ssl` |

`manage` is the explicit opt-in for the management scope needed to modify or cancel remote schedules. It does not describe local scheduling and cannot replace publishing permission. `manage:true` without `upload:true`, unknown fields and non-boolean values fail validation. The backend must not coerce or ignore capability fields.

Read-only authorization does not grant publishing or management access. Publishing adds only the upload scope. Remote management adds only `force-ssl` in addition to publish access. Callback processing fails closed if Google omits any requested scope.

## Facebook and TikTok

Facebook and TikTok use application-specific fixed scope sets. Their authorize endpoints accept empty request bodies, and Angular must not reuse YouTube capability fields. Facebook Page and TikTok account verification happens after authorization; neither flow may infer permission from a callback alone.

## Credential handling

Authorization requests do not accept credentials. Client IDs, client secrets and OAuth tokens remain handled by their dedicated write-only configuration or encrypted storage paths and must never appear in status responses or validation errors. Regression tests assert read-only authorization creates a provider URL without HTTP 422 and that unknown YouTube body fields still return HTTP 422.

No automated test contacts a real account or publishes media. Real OAuth consent, Google verification, app review and provider responses require manual acceptance.
