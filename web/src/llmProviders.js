const apiProviders = {
  openrouter: { label: "OpenRouter", keyLabel: "OpenRouter API key", credentials: "OpenRouter API key" },
  cloudflare: { label: "Cloudflare Workers AI", keyLabel: "Cloudflare API key",
    credentials: "Account ID và API key của Cloudflare Workers AI", modelLabel: "Gemma 4 26B A4B" },
  groq: { label: "Groq Cloud", keyLabel: "Groq API key", credentials: "Groq API key", modelLabel: "GPT-OSS 20B" },
};

export function apiProviderInfo(provider) {
  return Object.hasOwn(apiProviders, provider) ? apiProviders[provider] : null;
}

export function isApiAnswer(header = "") {
  return Object.values(apiProviders).some(({ label }) => header?.startsWith(label + " · "));
}
