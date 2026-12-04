import people from "./people.json";
import quotes from "./quotes.json";
export { people, quotes };
export type Quote = (typeof quotes)[number];
export type Person = (typeof people)[number];
export const path = (suffix = "") =>
  import.meta.env.BASE_URL.replace(/\/$/, "") + "/" + suffix;
export const profile = (id: string) =>
  people.find((person) => person.id === id)!;
export const displayDate = (date: string) => date.replaceAll("-", ".");
export const latest = (items: Quote[]) =>
  [...items].sort((a, b) => b.date.localeCompare(a.date));
export const timecode = (seconds: number) =>
  (seconds >= 3600 ? Math.floor(seconds / 3600) + ":" : "") +
  String(Math.floor((seconds % 3600) / 60)).padStart(2, "0") +
  ":" +
  String(seconds % 60).padStart(2, "0");
