export function initAnalysis() {
  const page = document.querySelector<HTMLElement>(".analysis-page");
  if (!page) return;
  const form = page.querySelector<HTMLFieldSetElement>(".speaker-filter");
  if (!form) return;

  const radios = Array.from(form.querySelectorAll<HTMLInputElement>("input"));
  const points = Array.from(
    page.querySelectorAll<HTMLAnchorElement>("[data-point]"),
  );
  const groups = Array.from(page.querySelectorAll<HTMLElement>("[data-group]"));
  const entries = Array.from(
    page.querySelectorAll<HTMLDetailsElement>("[data-analysis-id]"),
  );
  const status = page.querySelector<HTMLElement>("[data-highlight-status]")!;
  let selected = "";

  function choose(id: string) {
    selected =
      groups.find((group) => group.id === id)?.id ?? groups[0]?.id ?? "";
    for (const group of groups) {
      group.hidden = group.id !== selected;
      if (!group.hidden && !group.querySelector("details[open]")) {
        const first = group.querySelector<HTMLDetailsElement>("details");
        if (first) first.open = true;
      }
    }
    for (const point of points) {
      if (point.dataset.point === selected)
        point.setAttribute("aria-current", "true");
      else point.removeAttribute("aria-current");
    }
  }
  function highlight(person: string) {
    const radio = radios.find((r) => r.value === person) ?? radios[0];
    radio.checked = true;
    const matches = entries.filter((e) => e.dataset.person === radio.value);
    const matchingGroups = new Set(
      matches.map((e) => e.closest("[data-group]")?.id),
    );
    for (const point of points) {
      const match = matchingGroups.has(point.dataset.point!);
      point.toggleAttribute("data-muted", !!radio.value && !match);
      point.toggleAttribute("data-matching", !!radio.value && match);
    }
    for (const entry of entries)
      entry.toggleAttribute(
        "data-matching",
        !!radio.value && entry.dataset.person === radio.value,
      );
    status.textContent = radio.value
      ? (radio.labels?.[0]?.textContent?.trim() ?? "") +
        " 발언 " +
        matches.length +
        "건 강조"
      : "";
  }
  function restore() {
    const url = new URL(location.href);
    const hash = url.hash.slice(1);
    const target = entries.find((e) => e.id === hash);
    const group = groups.find((g) => g.id === hash);
    choose(target?.closest("[data-group]")?.id || group?.id || selected);
    highlight(url.searchParams.get("person") ?? "");
    if (target) {
      target.open = true;
      target.scrollIntoView({ block: "start" });
    }
  }
  for (const e of entries) e.open = false;
  form.hidden = false;
  page.classList.add("analysis-enhanced");
  restore();
  form.addEventListener("change", (e) => {
    if (!(e.target instanceof HTMLInputElement)) return;
    const person = e.target.value;
    const url = new URL(location.href);
    if (person) url.searchParams.set("person", person);
    else url.searchParams.delete("person");
    history.replaceState(null, "", url);
    highlight(person);
  });
  for (const point of points)
    point.addEventListener("click", (e) => {
      if (e.ctrlKey || e.altKey || e.metaKey || e.shiftKey) return;
      e.preventDefault();
      choose(point.dataset.point!);
      if (location.hash !== point.hash) history.pushState(null, "", point.hash);
      if (e.detail === 0 || matchMedia("(max-width:820px)").matches)
        document.getElementById(selected)?.querySelector("h3")?.focus();
    });
  page.addEventListener("click", (e) => {
    if (
      e.ctrlKey ||
      e.altKey ||
      e.metaKey ||
      e.shiftKey ||
      !(e.target instanceof Element)
    )
      return;
    const anchor = e.target.closest<HTMLAnchorElement>('a[href^="#quote-"]');
    if (anchor && location.hash === anchor.hash) restore();
  });
  window.addEventListener("popstate", restore);
  window.addEventListener("hashchange", restore);
}
