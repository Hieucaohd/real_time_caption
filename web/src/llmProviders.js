const apiProviders = {
  openrouter: { label: "OpenRouter", credentials: "OpenRouter API key" },
  cloudflare: { label: "Cloudflare Workers AI", credentials: "Account ID và API key của Cloudflare Workers AI" },
};

export function apiProviderInfo(provider) {
  return Object.hasOwn(apiProviders, provider) ? apiProviders[provider] : null;
}

export function isApiAnswer(header = "") {
  return Object.values(apiProviders).some(({ label }) => header?.startsWith(label + " · "));
}
