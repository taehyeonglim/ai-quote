import { pageSize, pageOf } from "../data/collection.mjs";
import type { Heart } from "./engagement-client";

export function initCollection(grid: HTMLElement, hearts: Map<string, Heart>) {
  const items = Array.from(grid.querySelectorAll<HTMLElement>(".share-card"));
  const toggle = document.querySelector<HTMLElement>(".layout-toggle")!;
  const form = document.querySelector<HTMLFormElement>(".filters");
  const storageKey = form ? "aiquote.archive.view" : "aiquote.home.view";
  const sort = document.querySelector<HTMLFieldSetElement>(".sort-filter");
  const pager = document.querySelector<HTMLElement>(".pager");
  const bar = document.querySelector<HTMLElement>(".collection-bar")!;
  const fields = form
    ? Array.from(
        form.querySelectorAll<HTMLInputElement | HTMLSelectElement>("[name]"),
      )
    : [];
  let page = 1,
    view = "cards",
    popular = false,
    loaded = false;
  toggle.hidden = false;
  if (sort) sort.hidden = false;

  function restore() {
    const params = new URLSearchParams(location.search);
    let saved: string | null = null;
    try {
      saved = localStorage.getItem(storageKey);
    } catch {}
    view = params.get("view") || saved || (form ? "list" : "cards");
    if (view !== "cards" && view !== "list") view = form ? "list" : "cards";
    for (const field of fields) {
      field.value = params.get(field.name) || "";
      if (field instanceof HTMLSelectElement && field.selectedIndex < 0)
        field.value = "";
    }
    popular = params.get("sort") === "hearts";
    page = Number(params.get("page") || 1);
    render();
    if (form) write(false);
  }
  function write(push: boolean) {
    const url = new URL(location.href);
    for (const field of fields) {
      if (field.value) url.searchParams.set(field.name, field.value);
      else url.searchParams.delete(field.name);
    }
    url.searchParams.set("view", view);
    if (popular) url.searchParams.set("sort", "hearts");
    else url.searchParams.delete("sort");
    if (page > 1) url.searchParams.set("page", String(page));
    else url.searchParams.delete("page");
    if (url.href !== location.href) {
      if (push) history.pushState(null, "", url);
      else history.replaceState(null, "", url);
    }
  }
  function go(n: number) {
    page = n;
    render();
    write(true);
    bar.focus({ preventScroll: true });
    bar.scrollIntoView({ block: "start" });
  }
  function pagination(pages: number) {
    if (!pager) return;
    const jump = document.querySelector<HTMLSelectElement>("#page-jump")!;
    jump.hidden = pager.hidden = pages <= 1;
    if (pager.dataset.range === page + "/" + pages) return;
    pager.dataset.range = page + "/" + pages;
    pager.replaceChildren();
    if (pages <= 1) return;
    function button(n: number, text: string) {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = text;
      b.disabled = n < 1 || n > pages;
      if (n === page) b.setAttribute("aria-current", "page");
      b.onclick = () => go(n);
      pager!.append(b);
    }
    button(page - 1, "이전");
    const start = Math.min(Math.max(1, page - 2), Math.max(1, pages - 4));
    for (let n = start; n <= Math.min(pages, start + 4); n++)
      button(n, String(n));
    const select = document.createElement("select");
    select.setAttribute("aria-label", "페이지 바로 이동");
    for (const control of [jump, select]) {
      control.replaceChildren();
      for (let n = 1; n <= pages; n++)
        control.add(
          new Option(n + " / " + pages, String(n), false, n === page),
        );
      control.onchange = () => go(Number(control.value));
    }
    pager.append(select);
    button(page + 1, "다음");
  }
  function render() {
    grid.classList.toggle("is-list", view === "list");
    toggle
      .querySelectorAll("button")
      .forEach((b) =>
        b.setAttribute("aria-pressed", String(b.dataset.view === view)),
      );
    if (!form || !sort) return;
    const [latest, likes] = sort.querySelectorAll("input");
    likes.disabled = !loaded;
    likes.checked = popular && loaded;
    latest.checked = !likes.checked;
    const query = new FormData(form);
    const terms = String(query.get("q") || "")
      .toLowerCase()
      .split(/\s+/)
      .filter(Boolean);
    const result = items.filter(
      (el) =>
        (!query.get("person") || query.get("person") === el.dataset.speaker) &&
        (!query.get("topic") || query.get("topic") === el.dataset.topic) &&
        terms.every((term) => el.dataset.search!.includes(term)),
    );
    const count = (el: HTMLElement) =>
      hearts.get(el.dataset.slug!)?.count ?? -1;
    if (likes.checked) result.sort((a, b) => count(b) - count(a));
    const slice = pageOf(result, page, view);
    page = slice.page;
    const focused = grid.contains(document.activeElement)
      ? (document.activeElement as HTMLElement)
      : null;
    const visible = new Set(slice.visible);
    for (const item of items) item.hidden = !visible.has(item);
    slice.visible.forEach((item: HTMLElement, i: number) => {
      if (grid.children[i] !== item) grid.insertBefore(item, grid.children[i]);
    });
    if (focused && !focused.closest("[hidden]")) {
      if (document.activeElement !== focused)
        focused.focus({ preventScroll: true });
    } else if (focused) bar.focus({ preventScroll: true });
    document.getElementById("total")!.textContent = String(result.length);
    document.getElementById("range")!.textContent =
      slice.pages > 1
        ? " · " +
          (slice.offset + 1) +
          "–" +
          (slice.offset + slice.visible.length) +
          "번째"
        : "";
    document.getElementById("empty")!.hidden = result.length > 0;
    pagination(slice.pages);
  }
  function changed(push = true) {
    page = 1;
    render();
    write(push);
  }
  toggle.querySelectorAll("button").forEach(
    (b) =>
      (b.onclick = () => {
        if (view === b.dataset.view) return;
        const offset = (page - 1) * pageSize(view);
        view = b.dataset.view!;
        page = 1 + Math.floor(offset / pageSize(view));
        try {
          localStorage.setItem(storageKey, view);
        } catch {}
        render();
        if (form || location.search) write(false);
      }),
  );
  form?.addEventListener("submit", (e) => e.preventDefault());
  // Keep one history entry per search edit instead of one per keystroke.
  let editing = false;
  form?.addEventListener("input", (e) => {
    const search = e.target instanceof HTMLInputElement;
    changed(!search || !editing);
    editing = search;
  });
  form?.addEventListener("focusout", () => {
    editing = false;
  });
  form?.addEventListener("reset", (e) => {
    e.preventDefault();
    for (const field of fields) field.value = "";
    popular = false;
    changed();
  });
  sort?.addEventListener("change", (e) => {
    popular = (e.target as HTMLInputElement).value === "hearts";
    changed();
  });
  if (form) window.addEventListener("popstate", restore);
  restore();
  return (available: boolean) => {
    loaded = available;
    if (popular) render();
    else if (sort)
      sort.querySelector<HTMLInputElement>('[value="hearts"]')!.disabled =
        !loaded;
  };
}
