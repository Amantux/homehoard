# AI features

All AI features are optional and off at first. HomeHoard works completely without them. Assist in Home Assistant
does not use these settings: see [Voice and Assist](Voice-and-Assist.md).

## Set up a provider

Open **Tools → AI provider**. Only the owner of the first household can change it.

| Provider | What you need |
|---|---|
| **Ollama** | An Ollama server at home, for example `http://192.168.1.20:11434`. Your data stays at home. |
| **Ollama Cloud** | An API key from ollama.com |
| **OpenAI-compatible** | An OpenAI key. Or the address of a local server such as LM Studio, vLLM or llama.cpp, which often needs no key |
| **Anthropic Claude** | An API key from Anthropic |

Select the provider, enter the address or the key, select **List models** to choose a model, then select **Save**.

> **Do you use OpenAI?** OpenAI shuts down `gpt-4o-mini`, `gpt-4o`, `gpt-4.1` and `gpt-4.1-mini` on
> **14 January 2027**. If one of them is saved on the Tools page, a warning shows below it. Select
> **Use gpt-6-luna**, then **Save**. If you use your own gateway, read
> [the details](../../homehoard/DOCS.md#ai-features).

`localhost` in the address means the HomeHoard container, not your computer. Use the IP address of the server.

## What you can do

- **Chat** (the 💬 button): ask where an item is, what is in a place, or tell it to label or move an item.
- **Describe** (✨ on an item page, or **Tools → AI descriptions** for all items): HomeHoard looks the item up
  online and saves a short description, so that search finds it by what it is. This needs an *Ollama web search
  key* from ollama.com, also if you use another provider.
- **Auto-categorize** and **Propose groupings** (**Tools → AI organize**): the AI suggests labels and
  collections. HomeHoard applies a label itself only if the AI is confident and the label already exists.
  Accept or reject all the others in **Review**.

## What goes to the provider

- HomeHoard sends your question and the items that the answer needs to the provider that you selected, and to
  no other AI service. For **Describe**, it also sends a web search to ollama.com.
- It does not send hidden items while [the vault](The-Vault.md) is locked.
- With Ollama or another server at home, the questions stay in your network.

## If it does not work

See [Troubleshooting: AI](Troubleshooting.md#ai), or the
[full list of AI errors](../ai-troubleshooting.md).
