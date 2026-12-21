/* The thread between an answer and its evidence. A citation chip lifts out of the answer, lands on the
   numbered badge in the source panel, and flies home when the panel closes. It is a copy that moves;
   the real controls never change place, and nothing here blocks input. */

let origin: { n: number; rect: DOMRect } | null = null;

function reduced(): boolean {
  return typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/** Called by whatever opens a source: remembers where the chip was. */
export function rememberOrigin(chip: Element | null, n: number): void {
  origin = chip ? { n, rect: chip.getBoundingClientRect() } : null;
}

function find(n: number): HTMLElement | null {
  const found = document.querySelector<HTMLElement>(`.citation[data-cite="${n}"], .source-chip[data-n="${n}"]`);
  return found && found.getClientRects().length ? found : null;
}

function ghost(text: string, from: DOMRect, round: boolean): HTMLElement {
  const piece = document.createElement("span");
  piece.className = "flight";
  piece.textContent = text;
  piece.setAttribute("aria-hidden", "true");
  Object.assign(piece.style, { left: `${from.left}px`, top: `${from.top}px`, width: `${from.width}px`, height: `${from.height}px`, borderRadius: round ? "999px" : "6px" });
  document.body.appendChild(piece);
  return piece;
}

function travel(text: string, from: DOMRect, to: DOMRect, done: () => void): void {
  const piece = ghost(text, from, true);
  const dx = to.left - from.left;
  const dy = to.top - from.top;
  const scale = Math.max(0.5, Math.min(1.6, to.width / Math.max(1, from.width)));
  const distance = Math.hypot(dx, dy);
  const lift = Math.min(36, distance * 0.12);
  const animation = piece.animate([
    { transform: "translate(0, 0) scale(1)", offset: 0 },
    { transform: `translate(${dx * 0.45}px, ${dy * 0.45 - lift}px) scale(${1 + (scale - 1) * 0.5 + 0.14})`, offset: 0.5 },
    { transform: `translate(${dx}px, ${dy}px) scale(${scale})`, offset: 1 },
  ], { duration: Math.round(Math.min(460, 240 + distance * 0.2)), easing: "cubic-bezier(0.22, 1, 0.36, 1)", fill: "forwards" });
  // The timer is a backstop: a chip must never be left hanging if a frame is skipped.
  let ended = false;
  const finish = () => { if (ended) return; ended = true; window.clearTimeout(backstop); piece.remove(); done(); };
  const backstop = window.setTimeout(finish, Math.round(Math.min(460, 240 + distance * 0.2)) + 120);
  animation.onfinish = finish;
  animation.oncancel = finish;
}

/** Where an element will rest once the panel it sits in has finished sliding in. */
function settled(element: HTMLElement): DOMRect {
  const rect = element.getBoundingClientRect();
  const panel = element.closest<HTMLElement>(".source-panel");
  if (!panel || typeof DOMMatrix === "undefined") return rect;
  const t = new DOMMatrix(getComputedStyle(panel).transform);
  return new DOMRect(rect.left - t.m41, rect.top - t.m42, rect.width, rect.height);
}

/** The source panel has mounted its badge: bring the chip in. */
export function flyIn(badge: HTMLElement | null, n: number): void {
  const from = origin;
  origin = null;
  if (!badge || !from || from.n !== n || reduced() || typeof badge.animate !== "function") return;
  const to = settled(badge);
  if (!to.width || !from.rect.width) return;
  badge.style.visibility = "hidden";
  travel(String(n), from.rect, to, () => { badge.style.visibility = ""; badge.animate([{ transform: "scale(1.22)" }, { transform: "scale(1)" }], { duration: 220, easing: "cubic-bezier(0.34, 1.45, 0.64, 1)" }); });
}

/** The panel is closing: the badge goes back to its chip, which answers with a quiet pulse. The chip is
 *  measured after the conversation has reflowed to its full width. */
export function flyBack(badge: HTMLElement | null, n: number): void {
  if (!badge || reduced() || typeof badge.animate !== "function") return;
  const from = badge.getBoundingClientRect();
  if (!from.width) return;
  window.requestAnimationFrame(() => window.requestAnimationFrame(() => {
    const chip = find(n);
    if (!chip) return;
    const to = chip.getBoundingClientRect();
    if (to.bottom < 0 || to.top > window.innerHeight) return;
    chip.style.visibility = "hidden";
    travel(String(n), from, to, () => {
      chip.style.visibility = "";
      chip.animate([{ boxShadow: "0 0 0 0 var(--hl)" }, { boxShadow: "0 0 0 7px transparent" }], { duration: 520, easing: "ease-out" });
    });
  }));
}
