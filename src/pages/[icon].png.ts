import type { APIRoute } from "astro";
import { renderFavicon } from "../lib/social-images.mjs";

export function getStaticPaths() {
  return [{icon: "favicon-16", size: 16}, {icon: "favicon-32", size: 32}, {icon: "apple-touch-icon", size: 180}]
    .map(({icon, size}) => ({params: {icon}, props: {size}}));
}

export const GET: APIRoute = async ({props}) => {
  const png = await renderFavicon(props.size);
  return new Response(new Uint8Array(png), {headers: {"Content-Type": "image/png"}});
};
