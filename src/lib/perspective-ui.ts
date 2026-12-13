export function initPerspective() {
  const map = document.querySelector<HTMLElement>("#people-map")!;
  const old = document.querySelector<HTMLElement>("#statements")!;
  const tabs = document.querySelectorAll<HTMLAnchorElement>(".view-switch a");
  const field = map.querySelector<HTMLElement>(".map-field");
  const pins = Array.from(map.querySelectorAll<HTMLAnchorElement>(".face-pin"));
  const articles = Array.from(
    map.querySelectorAll<HTMLElement>("[data-profile]"),
  );
  const primary = map.querySelector<HTMLSelectElement>("#map-primary")!;
  const other = map.querySelector<HTMLSelectElement>("#map-other")!;
  const panel = map.querySelector<HTMLElement>(".inspector")!;
  const close = map.querySelector<HTMLButtonElement>(".sheet-close")!;
  const mobile = matchMedia("(max-width:820px)");
  const find = (id: string | null) => pins.find((p) => p.dataset.id === id);
  const coord = (p: HTMLElement) => [
    Number(p.dataset.px),
    Number(p.dataset.py),
  ];
  const svg = field?.querySelector("svg");
  const links = pins.map(() => {
    const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
    const dot = document.createElementNS(line.namespaceURI!, "circle");
    dot.setAttribute("r", "3");
    svg!.append(line, dot);
    return { line, dot };
  });
  function layout() {
    if (!field || map.hidden) return;
    const w = field.clientWidth,
      h = field.clientHeight;
    const placed: number[][] = [];
    const selected: number[][] = [];
    pins.forEach((pin, i) => {
      const [x, y] = coord(pin),
        ax = w * (0.5 + 0.18 * x),
        ay = h * (0.5 - 0.17 * y);
      if (pin.hasAttribute("aria-current")) selected.push([ax, ay]);
      const width = pin.offsetWidth / 2 + 3,
        height = pin.offsetHeight / 2 + 3;
      let cx = ax,
        cy = ay;
      // Search nearest free label position without moving the data anchor.
      for (let j = 0; j < 12000; j++) {
        const radius = 3 * Math.sqrt(j),
          angle = j * 2.39996;
        const a = ax + Math.cos(angle) * radius,
          b = ay + Math.sin(angle) * radius;
        if (
          a < width ||
          a > w - width ||
          b < height + 32 ||
          b > h - height - 32
        )
          continue;
        if (
          Math.abs(b - h / 2) < height + 10 &&
          (a < width + 70 || a > w - width - 70)
        )
          continue;
        if (
          placed.some(
            ([u, v, r, t]) =>
              Math.abs(u - a) < r + width && Math.abs(v - b) < t + height,
          )
        )
          continue;
        cx = a;
        cy = b;
        break;
      }
      placed.push([cx, cy, width, height]);
      pin.style.left = cx + "px";
      pin.style.top = cy + "px";
      const { line, dot } = links[i];
      for (const [k, n] of Object.entries({ x1: ax, y1: ay, x2: cx, y2: cy }))
        line.setAttribute(k, String(n));
      dot.setAttribute("cx", String(ax));
      dot.setAttribute("cy", String(ay));
    });
    const connection = svg!.querySelector<SVGLineElement>(".compare-line")!;
    connection.style.display = selected.length === 2 ? "block" : "none";
    selected.forEach(([x, y], i) => {
      connection.setAttribute("x" + (i + 1), String(x));
      connection.setAttribute("y" + (i + 1), String(y));
    });
  }
  function render() {
    const url = new URL(location.href),
      hash = url.hash.slice(1);
    const legacy = hash
      ? hash !== "people-map" && !hash.startsWith("person-")
      : url.searchParams.get("view") === "quotes" ||
        (url.searchParams.has("person") && !url.searchParams.has("view"));
    old.hidden = !legacy;
    map.hidden = legacy;
    tabs.forEach((t, i) => {
      if (i === Number(legacy)) t.setAttribute("aria-current", "page");
      else t.removeAttribute("aria-current");
    });
    if (!field || legacy) return;
    const a =
      find(
        hash.startsWith("person-")
          ? hash.slice(7)
          : url.searchParams.get("person"),
      ) ?? pins[0];
    const b = find(url.searchParams.get("compare"));
    const pair = b && b !== a ? b : null;
    primary.value = a.dataset.id!;
    other.value = pair?.dataset.id ?? "";
    for (const opt of other.options) opt.disabled = opt.value === primary.value;
    for (const pin of pins) {
      if (pin === a || pin === pair) pin.setAttribute("aria-current", "true");
      else pin.removeAttribute("aria-current");
    }
    const diff = panel.querySelector<HTMLElement>(".map-difference")!;
    diff.hidden = !pair;
    panel.classList.toggle("paired", !!pair);
    const visible = articles.filter((el) => {
      el.hidden =
        el.dataset.profile !== primary.value &&
        el.dataset.profile !== other.value;
      el.style.order = el.dataset.profile === primary.value ? "0" : "1";
      for (const card of el.querySelectorAll<HTMLElement>(
        ".featured-evidence > div",
      ))
        card.hidden = false;
      el.querySelectorAll(".shared-topic").forEach((n) => n.remove());
      return !el.hidden;
    });
    if (pair) {
      const [x, y] = coord(a),
        [u, v] = coord(pair);
      const describe = (d: number, positive: string, negative: string) =>
        Math.abs(d) < 0.005
          ? "같음"
          : (d > 0 ? positive : negative) + " 쪽 " + Math.abs(d).toFixed(2);
      diff.textContent =
        pair.textContent!.trim() +
        " 대비 " +
        a.textContent!.trim() +
        " · 가로 " +
        describe(x - u, "사회", "기술") +
        " · 세로 " +
        describe(y - v, "가능성", "위험");
      const rows = visible.map((el) =>
        Array.from(el.querySelectorAll<HTMLElement>("[data-topic]")),
      );
      const common = rows[0].find(
        (r) =>
          r.dataset.topic &&
          rows[1].some((s) => s.dataset.topic === r.dataset.topic),
      );
      if (common)
        visible.forEach((el, i) => {
          const row = rows[i].find(
            (r) => r.dataset.topic === common.dataset.topic,
          )!;
          const shared = document.createElement("div");
          shared.className = "shared-topic";
          const heading = document.createElement("b");
          heading.textContent = "공통 주제 · " + row.dataset.topic;
          const link = row.querySelector("a")!;
          for (const existing of el.querySelectorAll<HTMLAnchorElement>(
            ".featured-evidence a",
          )) {
            if (existing.hash === link.hash)
              existing.parentElement!.hidden = true;
          }
          shared.append(heading, link.cloneNode(true));
          el.querySelector(".featured-evidence")!.prepend(shared);
        });
    }
    panel.scrollTop = 0;
    layout();
  }
  function navigate(view: string, person = "", compare = "") {
    const url = new URL(location.href);
    url.hash = "";
    url.searchParams.set("view", view);
    if (person) url.searchParams.set("person", person);
    else url.searchParams.delete("person");
    if (compare && compare !== person) url.searchParams.set("compare", compare);
    else url.searchParams.delete("compare");
    history.pushState(null, "", url);
    render();
    if (person && mobile.matches) {
      panel.classList.add("raised");
      close.focus({ preventScroll: true });
    }
  }
  tabs.forEach(
    (t, i) =>
      (t.onclick = (e) => {
        if (e.metaKey || e.ctrlKey || e.shiftKey) return;
        e.preventDefault();
        navigate(i ? "quotes" : "map");
        window.dispatchEvent(new Event("hashchange"));
      }),
  );
  if (field) {
    map.querySelector<HTMLElement>(".map-controls")!.hidden = false;
    close.hidden = false;
    close.onclick = () => {
      panel.classList.remove("raised");
      primary.focus({ preventScroll: true });
    };
    panel.onkeydown = (e) => {
      if (e.key === "Escape" && panel.classList.contains("raised"))
        close.click();
    };
    pins.forEach(
      (p) =>
        (p.onclick = (e) => {
          if (e.metaKey || e.ctrlKey || e.shiftKey) return;
          e.preventDefault();
          navigate("map", p.dataset.id, other.value);
        }),
    );
    primary.onchange = other.onchange = () =>
      navigate("map", primary.value, other.value);
    new ResizeObserver(layout).observe(field);
    document.fonts.ready.then(layout);
  }
  window.addEventListener("popstate", render);
  window.addEventListener("hashchange", render);
  document.addEventListener("click", (e) => {
    if (
      e.target instanceof Element &&
      e.target.closest('#people-map a[href^="#quote-"]') &&
      !e.ctrlKey &&
      !e.metaKey &&
      !e.shiftKey
    ) {
      old.hidden = false;
      panel.classList.remove("raised");
    }
  });
  render();
}
