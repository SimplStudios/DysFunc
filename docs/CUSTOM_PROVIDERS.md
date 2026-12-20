# Custom AI Providers Tutorial (`PROVIDERS.md`)

**DysFunction v3.5.8** (by **SimplStudios**, CLI command: `dysfunc`) lets you connect **any OpenAI-compatible AI provider** — cloud or 100% local — just by editing a simple Markdown file. No Python coding needed.

Your file lives at:

```text
~/.config/dysfunc/PROVIDERS.md
```

DysFunc creates this file automatically the first time you run `dysfunc ai` or `dysfunc settings`. You can also add providers interactively via `dysfunc settings` → **AI Provider & Custom Providers** → **+ Add custom OpenAI-compatible provider**.

---

## How the Format Works

Every provider is a `## provider-id` heading followed by simple `key: value` lines:

```markdown
## my-provider
name: My Friendly Name
base_url: https://api.example.com/v1
env_key: MY_PROVIDER_API_KEY
default_model:
auth_required: true
notes: Optional description
```

| Field | Required | Description |
| --- | --- | --- |
| `base_url` | **Yes** | OpenAI-compatible base URL (DysFunc calls `{base_url}/models` and `{base_url}/chat/completions`) |
| `name` | No | Friendly display name shown in menus |
| `env_key` | No | Environment variable DysFunc checks & auto-saves (supports comma-separated keys for rotation!) |
| `default_model` | No | Optional fallback model ID if you don't pick one interactively |
| `auth_required` | No | `true` (default) or `false` for local keyless servers like Ollama / LM Studio |
| `notes` | No | Optional note shown inside your file |

---

## Ready-to-Use Examples

Copy any block below into `~/.config/dysfunc/PROVIDERS.md` (outside `<!-- ... -->` comments), then select it inside `dysfunc settings` or `/provider`.

### 1. Ollama (100% Local & Free)

Start Ollama (`ollama serve`), then add:

```markdown
## ollama
name: Ollama (Local)
base_url: http://localhost:11434/v1
env_key: OLLAMA_API_KEY
auth_required: false
notes: Runs locally — no API key or internet required.
```

DysFunc automatically calls `http://localhost:11434/v1/models` to list every model you've pulled!

### 2. LM Studio (Local Desktop Server)

Start the Local Server inside LM Studio, then add:

```markdown
## lmstudio
name: LM Studio (Local)
base_url: http://localhost:1234/v1
auth_required: false
notes: Local OpenAI-compatible server from LM Studio.
```

### 3. vLLM (Self-Hosted)

```markdown
## vllm
name: vLLM Server
base_url: http://localhost:8000/v1
env_key: VLLM_API_KEY
auth_required: false
```

### 4. Mistral AI

```markdown
## mistral
name: Mistral AI
base_url: https://api.mistral.ai/v1
env_key: MISTRAL_API_KEY
auth_required: true
```

### 5. Together AI

```markdown
## together
name: Together AI
base_url: https://api.together.xyz/v1
env_key: TOGETHER_API_KEY
auth_required: true
```

### 6. DeepSeek

```markdown
## deepseek
name: DeepSeek
base_url: https://api.deepseek.com/v1
env_key: DEEPSEEK_API_KEY
auth_required: true
```

---

## API Key Rotation for Custom Providers

To avoid stopping mid-task when tokens or rate limits run out:

1. **Via environment variable** (auto-saved with `chmod 0600`):
   ```bash
   export MISTRAL_API_KEY="key_one,key_two,key_three"
   dysfunc ai
   ```
2. **Via DysFunc UI:** Run `/keys` (or `dysfunc settings` → **API Key Ring & Rotation**) → **Add API key(s)** and paste one key or a comma-separated batch.

When Key #1 hits HTTP 429 or runs out of tokens/quota (HTTP 402), DysFunc automatically prints:

```text
↻ Key #1 hit rate/token limit — switched to Key #2 automatically.
```

and keeps working seamlessly.

---

## Live Model Fetching

DysFunc never hardcodes stale model dropdowns. When you run `/model` (or pick a provider):

- It calls `{base_url}/models` live (caching the result in `~/.config/dysfunc/models_cache.json` for offline fallback).
- For large lists (like OpenRouter's hundreds of models), choose **Filter / search models by keyword...** to narrow down instantly.
- You can always choose **Refresh live list** or **Enter custom model ID manually...**.

## Troubleshooting

- **Models list returns 401/403:** Add your API key first with `/keys` (some providers require auth even to list models).
- **Connection refused on localhost:** Make sure Ollama (`ollama serve`) or LM Studio's Local Server is running and the port matches `base_url`.
- **Tool calling errors:** Choose a model that supports OpenAI-style function/tool calling.
