import { useEffect, useRef, useState, type ReactNode } from "react";
import { Dialog } from "../ui/Dialog";
import { Icon } from "../ui/Icon";

interface TechFrameProps {
  /** "Table", "Equation" or "Code": names the block for assistive technology and the expanded view. */
  label: string;
  /** What Copy puts on the clipboard: the original source, not the typeset text. */
  copyText: string;
  copyLabel: string;
  /** The block itself; rendered again, unscrolled, in the expanded view. */
  children: (expanded: boolean) => ReactNode;
  className?: string;
}

/** A wide technical block (table, equation) with two small controls: copy its source and inspect it at full size.
 *  The controls sit in the corner, reveal on hover or focus, and are always present on touch screens. */
export function TechFrame({ label, copyText, copyLabel, children, className = "" }: TechFrameProps) {
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const [wide, setWide] = useState(false);
  const [edge, setEdge] = useState<"start" | "middle" | "end" | undefined>(undefined);
  const frame = useRef<HTMLDivElement>(null);
  const timer = useRef(0);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  // Whether the block scrolls sideways: touch screens, which cannot hover, only advertise the controls then.
  useEffect(() => {
    const scroller = frame.current?.querySelector<HTMLElement>(":scope > .prose__table, :scope > .prose__math");
    if (!scroller) return;
    const measure = () => {
      const room = scroller.scrollWidth - scroller.clientWidth;
      setWide(room > 1);
      // Where the block is scrolled to, so its covered edge can fade and show that there is more.
      setEdge(room <= 1 ? undefined : scroller.scrollLeft <= 1 ? "start" : scroller.scrollLeft >= room - 1 ? "end" : "middle");
    };
    measure();
    scroller.addEventListener("scroll", measure, { passive: true });
    if (typeof ResizeObserver === "undefined") return () => scroller.removeEventListener("scroll", measure);
    const watcher = new ResizeObserver(measure);
    watcher.observe(scroller);
    if (scroller.firstElementChild) watcher.observe(scroller.firstElementChild);
    return () => { watcher.disconnect(); scroller.removeEventListener("scroll", measure); };
  }, []);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(copyText);
      setCopied(true);
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setCopied(false), 1400);
    } catch { setCopied(false); }
  };
  return (
    <div ref={frame} className={`tech ${className}`.trim()} data-overflow={wide ? "true" : undefined} data-edge={edge}>
      <div className="tech__tools" role="group" aria-label={`${label} actions`}>
        <button type="button" className="tech__tool" onClick={() => void copy()} aria-label={copied ? "Copied" : copyLabel}>
          <Icon name={copied ? "check" : "copy"} size={13} /><span>{copied ? "Copied" : "Copy"}</span>
        </button>
        <button type="button" className="tech__tool" onClick={() => setOpen(true)} aria-label={`Expand ${label.toLowerCase()}`}>
          <Icon name="expand" size={13} /><span>Expand</span>
        </button>
      </div>
      {children(false)}
      <Dialog open={open} title={label} size="wide" onClose={() => setOpen(false)}
        actions={<>
          <button type="button" className="button button--ghost" onClick={() => void copy()}>{copied ? "Copied" : copyLabel}</button>
          <span className="dialog__spacer" />
          <button type="button" className="button button--primary" onClick={() => setOpen(false)} autoFocus>Close</button>
        </>}>
        <div className="tech__expanded">{children(true)}</div>
      </Dialog>
    </div>
  );
}
