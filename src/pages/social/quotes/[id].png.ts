import type { APIRoute } from "astro";
import { profile, type Quote } from "../../../data/archive";
import { cardQuotes } from "../../../data/card-records";
import { renderQuotePreview } from "../../../lib/social-images.mjs";

export function getStaticPaths() {
  return cardQuotes.map(quote => ({params: {id: quote.id}, props: {quote}}));
}

export const GET: APIRoute = async ({props}) => {
  const q = props.quote as Quote;
  const png = await renderQuotePreview(q, profile(q.person));
  return new Response(new Uint8Array(png), {headers: {"Content-Type": "image/png"}});
};
