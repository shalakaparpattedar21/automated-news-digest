import type { CategoryKey, Story } from "../api/types";

export const CATEGORY_ORDER: CategoryKey[] = ["fundraising", "talent_move", "startup_hiring", "company_spotlight"];

export const CATEGORY_META: Record<CategoryKey, { label: string; short: string; blurb: string }> = {
  fundraising: { label: "Fundraising", short: "Fundraising", blurb: "Funding rounds, investors and capital raised." },
  talent_move: { label: "Talent / Leadership Moves", short: "Talent & Leadership", blurb: "Executive appointments and key leadership changes." },
  startup_hiring: { label: "Startups Hiring", short: "Startup Hiring", blurb: "Hiring announcements and notable open roles." },
  company_spotlight: { label: "Company Spotlight", short: "Company Spotlight", blurb: "Interesting startups, their products and market relevance." },
};

export function formatDate(iso: string | null | undefined, withTime = false): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  return d.toLocaleString("en-GB", withTime
    ? { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "UTC", timeZoneName: "short" }
    : { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
}

/** Company or person the story is about, straight from the extracted data (null when absent). */
export function entityName(s: Story): string | null {
  const v = s.category === "talent_move" ? s.data.person : s.data.company;
  return typeof v === "string" && v.trim() ? v : null;
}

export function hostname(url: string): string {
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return url; }
}

/** Only http(s) links are rendered as links; anything else is shown as text. */
export function isSafeUrl(url: string): boolean {
  try { const p = new URL(url).protocol; return p === "http:" || p === "https:"; } catch { return false; }
}

export function str(v: unknown): string | null {
  return typeof v === "string" && v.trim() ? v : null;
}

export function strList(v: unknown): string[] {
  return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string" && x.trim() !== "") : [];
}
