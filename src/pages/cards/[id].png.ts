import type { APIRoute } from "astro";
import { profile, type Quote } from "../../data/archive";
import { cardQuotes } from "../../data/card-records";
import { renderCard } from "../../lib/card-image.mjs";

export function getStaticPaths() {
  return cardQuotes.map(quote => ({params: {id: quote.id}, props: {quote}}));
}

export const GET: APIRoute = async ({props}) => {
  const quote = props.quote as Quote;
  const image = await renderCard(quote, profile(quote.person));
  return new Response(new Uint8Array(image), {headers: {"Content-Type": "image/png"}});
};
