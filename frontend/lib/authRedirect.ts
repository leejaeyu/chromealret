const DEFAULT_AFTER_LOGIN = "/dashboard";

export function safeNextPath(value: string | null | undefined): string {
  if (!value || !value.startsWith("/") || value.startsWith("//")) {
    return DEFAULT_AFTER_LOGIN;
  }
  try {
    const base = new URL("https://pricegap.local");
    const destination = new URL(value, base);
    if (destination.origin !== base.origin || destination.pathname === "/login") {
      return DEFAULT_AFTER_LOGIN;
    }
    return `${destination.pathname}${destination.search}${destination.hash}`;
  } catch {
    return DEFAULT_AFTER_LOGIN;
  }
}

export function loginUrlFor(returnTo: string): string {
  return `/login?next=${encodeURIComponent(safeNextPath(returnTo))}`;
}
