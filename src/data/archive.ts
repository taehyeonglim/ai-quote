import people from "./people.json";
import records from "./quotes.json";
import migrationReviews from "../../editorial/pending-at-migration.json";
export { people };
export type Quote = Omit<(typeof records)[number], "status"> & {
  status?: "published" | "rechecking" | "withdrawn";
  reviewNote?: string;
  reviewUrl?: string;
};
export const allQuotes = records as Quote[];
// Keep established profile URLs for corrected records. Research candidates live
// outside the published catalogue until their first quote clears editorial review.
const archivedSpeakers = new Set(allQuotes.map(q => q.person));
export const publishedPeople = people.filter(person => archivedSpeakers.has(person.id));
const reviewFiles = import.meta.glob("../../editorial/evidence/*.json");
const migrationIssues: Record<string, { reviewIssue: number }> = migrationReviews;
export function pendingReviewIssue(id: string) {
  return reviewFiles["../../editorial/evidence/" + id + ".json"]
    ? undefined
    : migrationIssues[id]?.reviewIssue;
}
export const quotes = allQuotes.filter((q) => q.status !== "withdrawn");
export type Person = (typeof people)[number];
export const path = (suffix = "") =>
  import.meta.env.BASE_URL.replace(/\/$/, "") + "/" + suffix;
export const profile = (id: string) =>
  people.find((person) => person.id === id)!;
export const displayDate = (date: string) => date.replaceAll("-", ".");
const seoulDay = new Intl.DateTimeFormat("sv-SE", {
  timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit",
});
export const editionDate = (timestamp: string) => displayDate(seoulDay.format(new Date(timestamp)));
export const latest = (items: Quote[]) =>
  [...items].sort((a, b) => b.date.localeCompare(a.date));
export const timecode = (seconds: number) =>
  (seconds >= 3600 ? Math.floor(seconds / 3600) + ":" : "") +
  String(Math.floor((seconds % 3600) / 60)).padStart(2, "0") +
  ":" +
  String(seconds % 60).padStart(2, "0");
