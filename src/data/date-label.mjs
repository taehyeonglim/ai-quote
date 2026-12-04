// Editorial receipts may store either a machine value or a Korean label.
export function dateLabel(kind) {
  if (kind === "publication") return "공개일";
  if (kind === "event") return "행사일";
  if (kind === "posted" || kind === "posting") return "게시일";
  return kind;
}
