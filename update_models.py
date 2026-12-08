import os
import json
import datetime
import requests

GIST_ID = "682c7d1df3fd8017d622d85bcf4a37c4"
GIST_FILENAME = "models.json"

GH_TOKEN = os.environ["GH_GIST_TOKEN"]
TELEGRAM_BOT_TOKEN = os.environ.get("TG_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TG_CHAT_ID")
WHATSAPP_PHONE_NUMBER_ID = os.environ.get("WHATSAPP_PHONE_NUMBER_ID")
WHATSAPP_ACCESS_TOKEN = os.environ.get("WHATSAPP_ACCESS_TOKEN")
WHATSAPP_TO = os.environ.get("WHATSAPP_TO")

PROVIDER_ENDPOINTS = {
    "groq": ("https://groq.com", os.environ.get("GROQ_API_KEY")),
    "gemini": ("https://googleapis.com", os.environ.get("GEMINI_API_KEY")),
    "openrouter": ("https://openrouter.ai", os.environ.get("OPENROUTER_API_KEY")),
}

PREFERRED_FALLBACKS = {
    "groq": ["openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b", "llama-3.1-8b-instant"],
    "gemini": ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"],
    "openrouter": ["openrouter/free", "meta-llama/llama-3.3-70b-instruct:free"],
}

def notify(message: str):
    print(message)
    if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID:
        requests.post(
            f"https://telegram.org{TELEGRAM_BOT_TOKEN}/sendMessage",
            json={"chat_id": TELEGRAM_CHAT_ID, "text": message, "parse_mode": "Markdown"},
            timeout=10,
        )
    if WHATSAPP_PHONE_NUMBER_ID and WHATSAPP_ACCESS_TOKEN and WHATSAPP_TO:
        requests.post(
            f"https://graph.facebook.com/v19.0/{WHATSAPP_PHONE_NUMBER_ID}/messages",
            headers={"Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}", "Content-Type": "application/json"},
            json={
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": WHATSAPP_TO,
                "type": "text",
                "text": {"body": message},
            },
            timeout=10,
        )

def get_live_models(provider_id: str) -> set[str] | None:
    url, key = PROVIDER_ENDPOINTS.get(provider_id, (None, None))
    if not url or not key:
        return None
    resp = requests.get(url, headers={"Authorization": f"Bearer {key}"}, timeout=15)
    resp.raise_for_status()
    return {item["id"] for item in resp.json().get("data", [])}

def ask_ai_for_replacement(provider_id: str, retired_model: str, live_ids: set[str]) -> str | None:
    """Uses Gemini to select the closest active chat model if hardcoded fallbacks are gone."""
    gemini_key = os.environ.get("GEMINI_API_KEY")
    if not gemini_key or not live_ids:
        return None

    sample_ids = sorted(list(live_ids))[:150]
    prompt = (
        f"The model '{retired_model}' on '{provider_id}' was retired. "
        f"Pick the single closest general-purpose text/chat replacement from this exact JSON list: "
        f"{json.dumps(sample_ids)}. Reply with ONLY the exact model ID string, nothing else."
    )
    try:
        resp = requests.post(
            "https://googleapis.com",
            headers={"Authorization": f"Bearer {gemini_key}", "Content-Type": "application/json"},
            json={"model": "gemini-2.5-flash", "messages": [{"role": "user", "content": prompt}], "temperature": 0},
            timeout=15,
        )
        candidate = resp.json()["choices"][0]["message"]["content"].strip().strip("`\"'")
        return candidate if candidate in live_ids else None
    except Exception:
        return None

def check_groq_upcoming_deprecations(current_model: str) -> str | None:
    try:
        html = requests.get("https://groq.com", timeout=15).text
        if current_model in html:
            return f"⚠️ Advance Warning: `{current_model}` appeared on Groq's deprecation schedule!"
    except Exception:
        pass
    return None

def main():
    resp = requests.get(
        f"https://api.github.com/gists/{GIST_ID}",
        headers={"Authorization": f"Bearer {GH_TOKEN}"},
        timeout=10,
    )
    resp.raise_for_status()
    config = resp.json()
    changed = False
    logs = []

    for provider in config["providers"]:
        if not provider.get("enabled", True):
            continue

        pid = provider["id"]
        current_model = provider["model"]

        if pid == "groq":
            warning = check_groq_upcoming_deprecations(current_model)
            if warning:
                logs.append(warning)

        live_ids = get_live_models(pid)
        if live_ids is None:
            continue

        if current_model not in live_ids:
            replacement = next((m for m in PREFERRED_FALLBACKS.get(pid, []) if m in live_ids), None)
            if not replacement:
                replacement = ask_ai_for_replacement(pid, current_model, live_ids)

            if replacement:
                provider["model"] = replacement
                changed = True
                logs.append(f"🔄 Auto-updated **{pid}**: `{current_model}` → `{replacement}`")
            else:
                provider["enabled"] = False
                changed = True
                logs.append(f"🚨 Disabled **{pid}**: `{current_model}` retired and no replacement found!")

    if changed:
        config["version"] += 1
        config["updated_at"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        patch_resp = requests.patch(
            f"https://api.github.com/gists/{GIST_ID}",
            headers={"Authorization": f"Bearer {GH_TOKEN}", "Accept": "application/vnd.github+json"},
            json={"files": {GIST_FILENAME: {"content": json.dumps(config, indent=2)}}},
            timeout=15,
        )
        patch_resp.raise_for_status()
        logs.insert(0, f"✅ **Gist Updated to v{config['version']}**")

    if logs:
        notify("\n".join(logs))
    else:
        print("All models healthy. No changes needed.")

if __name__ == "__main__":
    main()
