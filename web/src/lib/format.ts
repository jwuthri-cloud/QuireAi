/** Short human-readable numbers. */

export function formatTokens(tokens: number): string {
  if (tokens < 1000) return String(tokens);
  if (tokens < 100_000) return `${(tokens / 1000).toFixed(1).replace(/\.0$/, "")}k`;
  if (tokens < 1_000_000) return `${Math.round(tokens / 1000)}k`;
  return `${(tokens / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1).replace(/\.0$/, "")} MB`;
}

export function formatSeconds(seconds: number): string {
  if (seconds < 10) return `${seconds.toFixed(1)} s`;
  if (seconds < 60) return `${Math.round(seconds)} s`;
  return `${Math.floor(seconds / 60)} min ${Math.round(seconds % 60)} s`;
}

/** How long a run took: "120 ms", "3.2 s", "42 s", "3 min 5 s", "1 h 2 min". */
export function formatDuration(seconds: number): string {
  if (seconds < 0.9995) return `${Math.max(1, Math.round(seconds * 1000))} ms`;
  if (seconds < 9.95) return `${seconds.toFixed(1)} s`;
  const whole = Math.round(seconds);
  if (whole < 60) return `${whole} s`;
  if (whole < 3600) return `${Math.floor(whole / 60)} min ${whole % 60} s`;
  const minutes = Math.round(seconds / 60);
  return `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

/** The calendar day of `date` in a time zone (the reader's own by default): its year, and its number in a count of days. */
function dayOf(date: Date, timeZone: string | undefined): { year: number; index: number } {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "numeric", day: "numeric" }).formatToParts(date);
  const part = (type: string) => Number(parts.find((entry) => entry.type === type)?.value);
  return { year: part("year"), index: Math.round(Date.UTC(part("year"), part("month") - 1, part("day")) / 86_400_000) };
}

/**
 * When something happened, for someone who reads it at `now`: the nearer, the shorter. "just now",
 * "12 min ago", "today 14:05", "yesterday 09:30", "3 Dec, 14:05", "3 Dec 2025, 14:05". The clock and
 * the date are written the way of `locale` (the reader's own by default).
 */
export function formatWhen(when: Date, now: Date, locale?: string, timeZone?: string): string {
  const seconds = (now.getTime() - when.getTime()) / 1000;
  if (seconds < 60 && seconds > -60) return "just now";
  if (seconds >= 60 && seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  const clock = new Intl.DateTimeFormat(locale, { timeZone, hour: "2-digit", minute: "2-digit" }).format(when);
  const [then, today] = [dayOf(when, timeZone), dayOf(now, timeZone)];
  if (then.index === today.index) return `today ${clock}`;
  if (then.index === today.index - 1) return `yesterday ${clock}`;
  const year = then.year === today.year ? undefined : "numeric";
  return `${new Intl.DateTimeFormat(locale, { timeZone, day: "numeric", month: "short", year }).format(when)}, ${clock}`;
}

/** The day and the time in full, to the second: "Saturday, 5 December 2026 at 14:05:32". */
export function formatExact(when: Date, locale?: string, timeZone?: string): string {
  return new Intl.DateTimeFormat(locale, { timeZone, dateStyle: "full", timeStyle: "medium" }).format(when);
}

export function formatAgo(unixSeconds: number, now = Date.now() / 1000): string {
  const seconds = Math.max(0, now - unixSeconds);
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86_400) return `${Math.floor(seconds / 3600)} h ago`;
  return `${Math.floor(seconds / 86_400)} d ago`;
}

export function plural(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? "" : "s"}`;
}
