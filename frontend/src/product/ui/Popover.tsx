import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";

export type Placement = "below" | "above" | "right";
export type Align = "start" | "end" | "center";

interface PopoverProps {
  anchor: RefObject<HTMLElement | null>;
  open: boolean;
  /** Called on Escape or a press outside; `restore` asks the owner to return focus to the anchor. */
  onClose: (restore: boolean) => void;
  placement?: Placement;
  align?: Align;
  /** At least as wide as the anchor (selects). */
  matchWidth?: boolean;
  className?: string;
  children: ReactNode;
  /** Props for the floating element itself (role, id, aria-*). */
  surface?: Record<string, unknown>;
  surfaceRef?: RefObject<HTMLDivElement | null>;
}

const MARGIN = 8;
const GAP = 6;

/** A floating surface anchored to a control: rendered at the top of the document so no scroll
 *  container clips it, flipped when there is no room, kept on screen, and closed by Escape or
 *  a press outside. */
export function Popover({ anchor, open, onClose, placement = "below", align = "start", matchWidth = false, className = "",
  children, surface = {}, surfaceRef }: PopoverProps) {
  const ownRef = useRef<HTMLDivElement>(null);
  const ref = surfaceRef ?? ownRef;
  const [style, setStyle] = useState<CSSProperties>({ visibility: "hidden" });
  const [side, setSide] = useState<Placement>(placement);

  useLayoutEffect(() => {
    if (!open) return undefined;
    const place = () => {
      const target = anchor.current;
      const element = ref.current;
      if (!target || !element) return;
      const box = target.getBoundingClientRect();
      const width = Math.max(element.offsetWidth, matchWidth ? box.width : 0);
      const height = element.scrollHeight;
      const viewportW = window.innerWidth;
      const viewportH = window.innerHeight;
      let top: number;
      let left: number;
      let chosen = placement;
      let maxHeight: number;
      if (placement === "right") {
        left = box.right + GAP;
        if (left + width > viewportW - MARGIN) { left = box.left - GAP - width; }
        top = Math.min(Math.max(MARGIN, box.top), viewportH - MARGIN - Math.min(height, viewportH - 2 * MARGIN));
        maxHeight = viewportH - 2 * MARGIN;
      } else {
        const below = viewportH - box.bottom - GAP - MARGIN;
        const above = box.top - GAP - MARGIN;
        if (placement === "below" && height > below && above > below) chosen = "above";
        if (placement === "above" && height > above && below > above) chosen = "below";
        maxHeight = Math.max(120, chosen === "below" ? below : above);
        const shown = Math.min(height, maxHeight);
        top = chosen === "below" ? box.bottom + GAP : box.top - GAP - shown;
        left = align === "start" ? box.left : align === "end" ? box.right - width : box.left + box.width / 2 - width / 2;
      }
      left = Math.min(Math.max(MARGIN, left), Math.max(MARGIN, viewportW - MARGIN - width));
      setSide(chosen);
      setStyle({ top, left, maxHeight, ...(matchWidth ? { minWidth: box.width } : {}) });
    };
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open, anchor, ref, placement, align, matchWidth, children]);

  useEffect(() => {
    if (!open) return undefined;
    const onPointer = (event: PointerEvent) => {
      const target = event.target as Node;
      if (ref.current?.contains(target) || anchor.current?.contains(target)) return;
      onClose(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") { event.stopPropagation(); onClose(true); }
    };
    document.addEventListener("pointerdown", onPointer, true);
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("pointerdown", onPointer, true);
      document.removeEventListener("keydown", onKey, true);
    };
  }, [open, anchor, ref, onClose]);

  if (!open) return null;
  // Inside a modal dialog the popover must live in the dialog's top layer to be visible and clickable.
  const host = (anchor.current?.closest("dialog[open]") as HTMLElement | null) ?? document.body;
  return createPortal(
    <div ref={ref} className={`popover popover--${side}${className ? ` ${className}` : ""}`} style={style} {...surface}>
      {children}
    </div>,
    host,
  );
}
