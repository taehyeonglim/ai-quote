export function initAnalysis() {
  const page = document.querySelector<HTMLElement>(".analysis-page");
  if (!page) return;
  const form = page.querySelector<HTMLFieldSetElement>(".speaker-filter")!;
  const radios = Array.from(form.querySelectorAll<HTMLInputElement>("input"));
  const points = Array.from(
    page.querySelectorAll<HTMLAnchorElement>("[data-point]"),
  );
  const groups = Array.from(page.querySelectorAll<HTMLElement>("[data-group]"));
  const buckets = Array.from(
    page.querySelectorAll<HTMLElement>("[data-bucket]"),
  );
  const entries = Array.from(
    page.querySelectorAll<HTMLDetailsElement>("[data-analysis-id]"),
  );
  const firstRadio = radios[0];
  let person = "";
  let selected = "";
  const visibleEntries = (section: HTMLElement) =>
    Array.from(
      section.querySelectorAll<HTMLDetailsElement>("[data-analysis-id]"),
    ).filter((entry) => !entry.hidden);

  function apply(preferred: string) {
    for (const entry of entries)
      entry.hidden = !!person && entry.dataset.person !== person;
    const visible = entries.filter((entry) => !entry.hidden);
    const sizes = new Map(groups.map((g) => [g.id, visibleEntries(g).length]));
    selected = sizes.get(preferred)
      ? preferred
      : (groups.find((g) => sizes.get(g.id))?.id ?? "");
    for (const group of groups) {
      group.hidden = group.id !== selected;
      group.querySelector("[data-group-count]")!.textContent = String(
        sizes.get(group.id),
      );
      if (!group.hidden) {
        const items = visibleEntries(group);
        if (!items.some((entry) => entry.open)) items[0].open = true;
      }
    }
    for (const point of points) {
      const key = point.dataset.point!;
      const size = sizes.get(key) ?? 0;
      point.hidden = size === 0;
      point.firstElementChild!.textContent = String(size);
      point.setAttribute(
        "aria-label",
        `개방성 ${point.dataset.x}, 사회 전망 ${point.dataset.y}의 발언 ${size}건 보기`,
      );
      if (key === selected) point.setAttribute("aria-current", "true");
      else point.removeAttribute("aria-current");
    }
    let singles = 0;
    for (const bucket of buckets) {
      const total = visibleEntries(bucket).length;
      bucket.querySelector("[data-bucket-count]")!.textContent = String(total);
      bucket.querySelector<HTMLElement>(".analysis-empty")!.hidden = total > 0;
      if (bucket.dataset.bucket !== "neither") singles += total;
    }
    page!.querySelector("[data-total]")!.textContent = String(visible.length);
    page!.querySelector("[data-paired-total]")!.textContent = String(
      [...sizes.values()].reduce((a, b) => a + b, 0),
    );
    page!.querySelector("[data-single-count]")!.textContent = String(singles);
    page!.querySelector<HTMLElement>("[data-chart-empty]")!.hidden =
      Boolean(selected);
  }
  function restore() {
    const url = new URL(location.href);
    const hash = url.hash.slice(1);
    const target = entries.find((entry) => entry.id === hash);
    let radio =
      radios.find((r) => r.value === url.searchParams.get("person")) ??
      firstRadio;
    if (target && radio.value && radio.value !== target.dataset.person) {
      radio = firstRadio;
      url.searchParams.delete("person");
      history.replaceState(null, "", url);
    }
    person = radio.value;
    radio.checked = true;
    apply(target?.closest<HTMLElement>("[data-group]")?.id || hash || selected);
    if (target) {
      target.open = true;
      target.scrollIntoView({ block: "start" });
    }
  }
  for (const entry of entries) entry.open = false;
  form.hidden = false;
  page.querySelector<HTMLElement>(".interactive-hint")!.hidden =
    points.length === 0;
  page.classList.add("analysis-enhanced");
  restore();
  form.addEventListener("change", (event) => {
    if (!(event.target instanceof HTMLInputElement)) return;
    const url = new URL(location.href);
    person = event.target.value;
    if (person) url.searchParams.set("person", person);
    else url.searchParams.delete("person");
    url.hash = "";
    history.replaceState(null, "", url);
    apply(selected);
  });
  for (const point of points)
    point.addEventListener("click", (event) => {
      if (event.altKey || event.metaKey || event.ctrlKey || event.shiftKey)
        return;
      event.preventDefault();
      apply(point.dataset.point!);
      const url = new URL(location.href);
      url.hash = selected;
      if (location.hash !== url.hash) history.pushState(null, "", url);
      if (event.detail === 0 || matchMedia("(max-width: 820px)").matches) {
        document.getElementById(selected)?.querySelector("h3")?.focus();
      }
    });
  window.addEventListener("popstate", restore);
  window.addEventListener("hashchange", restore);
}
