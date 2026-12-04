import {
  engagementConfigured,
  getHearts,
  getVisitor,
  setHeart,
  type Heart,
  type Voter,
} from "./engagement-client";

export function initGallery() {
  const grid = document.querySelector<HTMLElement>(".share-grid");
  if (!grid) return;
  const cards = Array.from(grid.querySelectorAll<HTMLElement>(".share-card"));
  const speakers =
    document.querySelector<HTMLFieldSetElement>(".speaker-filter")!;
  const sort = document.querySelector<HTMLFieldSetElement>(".sort-filter")!;
  const popular = sort.querySelector<HTMLInputElement>('[value="hearts"]')!;
  const latest = sort.querySelector<HTMLInputElement>('[value="latest"]')!;
  const count = document.querySelector<HTMLElement>("[data-count]")!;
  const status = document.querySelector<HTMLElement>(".engagement-status")!;
  const values = new Map<string, Heart>();
  const pending = new Set<string>();
  const revision = new Map<string, number>();
  const counts = new Intl.NumberFormat("ko-KR", { notation: "compact" });
  const url = new URL(location.href);
  let voter: Voter | undefined;
  let preferredSort =
    url.searchParams.get("sort") === "latest" ? "latest" : "hearts";
  let loaded = false;
  let refreshing = false;
  const radios = Array.from(
    speakers.querySelectorAll<HTMLInputElement>("input"),
  );
  let speaker =
    radios.find((option) => option.value === url.searchParams.get("person")) ??
    radios[0];
  speaker.checked = true;

  function writeURL() {
    if (speaker.value) url.searchParams.set("person", speaker.value);
    else url.searchParams.delete("person");
    if (preferredSort === "latest") url.searchParams.set("sort", "latest");
    else url.searchParams.delete("sort");
    history.replaceState(null, "", url);
  }
  function filter() {
    let visible = 0;
    for (const card of cards) {
      card.hidden =
        Boolean(speaker.value) && card.dataset.speaker !== speaker.value;
      if (!card.hidden) visible++;
    }
    count.textContent = String(visible);
  }
  function reorder() {
    const focused = grid!.contains(document.activeElement)
      ? (document.activeElement as HTMLElement)
      : null;
    const keyboardFocus = focused?.matches(":focus-visible");
    // Start from the server's latest-first order. A stable sort preserves that order for tied counts.
    const ranking = [...cards];
    if (loaded && preferredSort === "hearts")
      ranking.sort(
        (a, b) =>
          (values.get(b.dataset.slug!)?.count ?? -1) -
          (values.get(a.dataset.slug!)?.count ?? -1),
      );
    ranking.forEach((card, i) => {
      const at = grid!.children[i];
      if (at !== card) grid!.insertBefore(card, at);
    });
    if (focused && document.activeElement !== focused)
      focused.focus({ preventScroll: true });
    if (focused && keyboardFocus) {
      const rect = focused.getBoundingClientRect();
      if (rect.top < 0 || rect.bottom > window.innerHeight) {
        focused.scrollIntoView({ block: "nearest", inline: "nearest" });
      }
    }
    popular.disabled = !loaded;
    popular.checked = loaded && preferredSort === "hearts";
    latest.checked = !popular.checked;
  }
  function renderHeart(card: HTMLElement) {
    const slug = card.dataset.slug!;
    const value = values.get(slug);
    const button = card.querySelector<HTMLButtonElement>(".card-heart")!;
    button.querySelector<HTMLElement>("[data-hearts]")!.textContent = value
      ? counts.format(value.count)
      : "—";
    button.setAttribute("aria-pressed", String(value?.liked ?? false));
    button.setAttribute(
      "aria-label",
      value
        ? "하트 " + value.count.toLocaleString("ko-KR") + "개"
        : "하트 집계 대기",
    );
    button.title = value?.liked ? "하트 취소" : "하트 누르기";
    button.disabled = !loaded || !value || !voter?.persistent;
    button.setAttribute(
      "aria-disabled",
      String(button.disabled || pending.has(slug)),
    );
  }
  async function changeHeart(card: HTMLElement) {
    const slug = card.dataset.slug!;
    const before = values.get(slug);
    if (!loaded || !voter?.persistent || !before || pending.has(slug)) return;
    const desired = !before.liked;
    const feedback = card.querySelector<HTMLElement>(".heart-feedback")!;
    pending.add(slug);
    revision.set(slug, (revision.get(slug) || 0) + 1);
    renderHeart(card);
    feedback.textContent = "";
    try {
      values.set(slug, await setHeart(voter, slug, desired));
    } catch {
      // A lost response can follow a successful write. Read back before offering a retry.
      try {
        const confirmed = (await getHearts(voter, [slug])).get(slug);
        if (confirmed) values.set(slug, confirmed);
        if (!confirmed || confirmed.liked !== desired)
          throw new Error("Unconfirmed vote");
      } catch {
        feedback.textContent =
          "하트를 확인할 수 없습니다. 연결 후 다시 눌러 주세요.";
      }
    } finally {
      pending.delete(slug);
      revision.set(slug, (revision.get(slug) || 0) + 1);
      renderHeart(card);
      reorder();
    }
  }
  async function refresh() {
    if (refreshing || pending.size) return;
    refreshing = true;
    const started = new Map(revision);
    try {
      if (!engagementConfigured) throw new Error("서비스 미설정");
      voter = await getVisitor();
      const next = await getHearts(
        voter,
        cards.map((card) => card.dataset.slug!),
      );
      for (const card of cards) {
        const slug = card.dataset.slug!;
        if (pending.has(slug) || started.get(slug) !== revision.get(slug))
          continue;
        const value = next.get(slug);
        if (value) values.set(slug, value);
        else values.delete(slug);
      }
      loaded = values.size > 0;
      status.textContent = !voter.persistent
        ? "브라우저 저장소를 사용할 수 있어야 하트를 남길 수 있습니다."
        : values.size !== cards.length
          ? "일부 카드의 하트 집계를 기다리고 있습니다."
          : "";
    } catch {
      loaded = false;
      values.clear();
      status.textContent =
        "하트 집계에 연결할 수 없어 발언일 최신순으로 표시합니다.";
    } finally {
      refreshing = false;
      cards.forEach(renderHeart);
      reorder();
    }
  }

  speakers.hidden = false;
  sort.hidden = false;
  filter();
  reorder();
  if (engagementConfigured)
    status.textContent = "하트 집계를 불러오는 중입니다.";
  speakers.addEventListener("change", (event) => {
    if (!(event.target instanceof HTMLInputElement)) return;
    speaker = event.target;
    filter();
    writeURL();
  });
  sort.addEventListener("change", (event) => {
    if (!(event.target instanceof HTMLInputElement)) return;
    preferredSort = event.target.value;
    reorder();
    writeURL();
  });
  cards.forEach((card) =>
    card
      .querySelector(".card-heart")!
      .addEventListener("click", () => void changeHeart(card)),
  );
  window.addEventListener("online", refresh);
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) void refresh();
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) void refresh();
  });
  void refresh();
}
