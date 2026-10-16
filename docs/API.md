# DocMaster — `/dm/` API reference

All routes require `Authorization: Bearer {jwt}` except where marked **(no
auth)**. Responses include `X-DM-Build`, `X-DM-Node`, `X-DM-Version`. Errors are
`{"error_code","message"}`. Interactive docs: `GET /dm/docs`.

## Vault — `/dm/vault/`
| Method | Path | Role | Description |
|--------|------|------|-------------|
| POST | `/dm/vault/auth/login` | **(no auth)** | Issue RS256 JWT |
| POST | `/dm/vault/auth/logout` | any | Audit logout (token is stateless) |
| GET | `/dm/vault/auth/me` | any | Current operator |
| GET | `/dm/vault/setup/status` | **(no auth)** | First-boot completion flag |
| POST | `/dm/vault/setup` | **(no auth, pre-setup)** | Run first-boot wizard |
| GET | `/dm/vault/settings` | operator | All config (secrets masked) |
| PATCH | `/dm/vault/settings` | admin | Update config (encrypts secret keys) |
| GET | `/dm/vault/operators` | admin | List operators |
| POST | `/dm/vault/operators` | admin | Create operator |
| PATCH | `/dm/vault/operators/{id}` | admin | Update operator |
| GET | `/dm/vault/license` | any | License state + fingerprint |
| POST | `/dm/vault/license/activate` | admin | Activate a license key |

## Core — `/dm/core/`
| Method | Path | Role | Description |
|--------|------|------|-------------|
| GET | `/dm/core/documents` | any | Paginated list (`page,limit,status,doc_type,search,date_from,date_to`) |
| GET | `/dm/core/documents/{id}` | any | Detail + extractions + timeline |
| GET | `/dm/core/documents/{id}/markdown` | any | Rendered/edited Markdown body |
| PUT | `/dm/core/documents/{id}/body` | reviewer | Save an edited Markdown body |
| POST | `/dm/core/documents/{id}/export` | operator | Export JSON/CSV/PDF/XLSX/**MD/DOCX** |
| POST | `/dm/core/export-body` | operator | Export arbitrary Markdown → md/docx/pdf/txt |
| POST | `/dm/core/documents/{id}/corrections` | reviewer | Save field corrections |
| PATCH | `/dm/core/documents/{id}/status` | reviewer | Status transition (state machine) |
| POST | `/dm/core/search` | any | Semantic + keyword search |
| GET | `/dm/core/stats` | any | Dashboard KPIs |

## Flux — `/dm/flux/`
| Method | Path | Role | Description |
|--------|------|------|-------------|
| POST | `/dm/flux/push` | operator | Upload (`multipart/form-data`) |
| POST | `/dm/flux/convert` | operator | Synchronous drag-and-drop → Markdown (no queue, nothing stored) |
| GET | `/dm/flux/queue` | any | Queue depths + active jobs |
| POST | `/dm/flux/requeue` | operator | Re-process a document |
| GET | `/dm/flux/job/{id}` | any | Job detail |
| POST | `/dm/flux/job/{id}/retry` | operator | Re-queue a failed job |
| DELETE | `/dm/flux/job/{id}` | operator | Cancel a queued job |

## Mind — `/dm/mind/`
| Method | Path | Role | Description |
|--------|------|------|-------------|
| GET | `/dm/mind/status` | any | Active provider, availability, model, latency |
| GET | `/dm/mind/models` | any | Models for the active provider |
| POST | `/dm/mind/infer` | operator | Direct inference (active provider) |
| POST | `/dm/mind/transform` | operator | AI-assisted edit: apply an instruction to a block of text |

**Provider layer.** `/dm/mind/*` and extraction route through the model router
(`llm_provider` setting): local **Ollama** by default, or an opt-in Anthropic
cloud provider — **`claude_oauth`** (Claude CLI OAuth bearer token from
`claude setup-token`; `Authorization: Bearer` + `anthropic-beta: oauth-2025-04-20`)
or **`claude_api`** (x-api-key). Cloud providers only call out when
`claude_allow_egress=true` (air-gap default is `false`). Embeddings are **always**
local `nomic-embed-text` (768-dim) regardless of the active chat provider.

## Bridge — `/dm/bridge/`
| Method | Path | Role | Description |
|--------|------|------|-------------|
| GET | `/dm/bridge/connectors` | any | Connectors + state |
| PATCH | `/dm/bridge/connectors/{name}` | admin | Enable/disable/configure |
| POST | `/dm/bridge/connectors/{name}/test` | operator | Connectivity/config check |
| POST | `/dm/bridge/connectors/{name}/sync` | operator | Trigger sync |

## Sentinel — `/dm/sentinel/`
| Method | Path | Role | Description |
|--------|------|------|-------------|
| GET | `/dm/sentinel/health` | **(no auth)** | Overall status + component + top-bar stats |
| POST | `/dm/sentinel/diagnostics` | operator | Full diagnostic suite |
| GET | `/dm/sentinel/logs` | operator | Recent structured log entries |
| WS | `/dm/sentinel/logs/stream?token=` | token | Live log stream |

## Insights — `/dm/insights/` (v1.1)
| Method | Path | Role | Description |
|--------|------|------|-------------|
| GET | `/dm/insights/overview` | any | Volume, entity, anomaly counts |
| GET | `/dm/insights/trends` | any | Time-bucketed volume (`bucket_size`) |
| GET | `/dm/insights/entities` | any | Entity list |
| GET | `/dm/insights/entities/{id}` | any | Entity + linked docs |
| GET | `/dm/insights/anomalies` | any | Anomaly list (`severity`) |
| POST | `/dm/insights/anomalies/{id}/acknowledge` | operator | Acknowledge |
| POST | `/dm/insights/query` | any | NL query (SQL allowlist) |
| GET/POST | `/dm/insights/reports` | any/operator | List / generate |
| GET | `/dm/insights/reports/{id}/download` | any | Download report |

## Example

```bash
TOKEN=$(curl -s localhost:8080/dm/vault/auth/login \
  -H 'content-type: application/json' \
  -d '{"username":"admin","password":"…"}' | jq -r .access_token)

curl -s localhost:8080/dm/flux/push -H "Authorization: Bearer $TOKEN" \
  -F file=@deed.pdf -F priority=high

curl -s localhost:8080/dm/core/stats -H "Authorization: Bearer $TOKEN" | jq
```
