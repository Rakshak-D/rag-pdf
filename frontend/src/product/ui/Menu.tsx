import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { Icon, type IconName } from "./Icon";

export interface MenuItem {
  label: string;
  icon?: IconName;
  onSelect: () => void;
  danger?: boolean;
  disabled?: boolean;
}

interface MenuProps {
  label: string;
  items: MenuItem[];
  trigger?: ReactNode;
  triggerClassName?: string;
  align?: "start" | "end";
  placement?: "below" | "above";
}

/** A button-triggered menu following the WAI-ARIA menu button pattern. */
export function Menu({ label, items, trigger, triggerClassName = "icon-button", align = "end", placement = "below" }: MenuProps) {
  const [open, setOpen] = useState(false);
  const [focusIndex, setFocusIndex] = useState(0);
  const id = useId();
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);

  useEffect(() => {
    if (!open) return undefined;
    const onPointer = (event: PointerEvent) => {
      if (root.current && !root.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", onPointer);
    return () => document.removeEventListener("pointerdown", onPointer);
  }, [open]);

  useEffect(() => {
    if (open) itemRefs.current[focusIndex]?.focus();
  }, [open, focusIndex]);

  const enabled = items.map((item, index) => (item.disabled ? -1 : index)).filter((index) => index >= 0);
  const move = (delta: number) => {
    if (!enabled.length) return;
    const position = enabled.indexOf(focusIndex);
    setFocusIndex(enabled[(position + delta + enabled.length) % enabled.length] ?? 0);
  };
  const close = (restore = true) => {
    setOpen(false);
    if (restore) button.current?.focus();
  };
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === "Escape") { event.preventDefault(); close(); }
    else if (event.key === "ArrowDown") { event.preventDefault(); move(1); }
    else if (event.key === "ArrowUp") { event.preventDefault(); move(-1); }
    else if (event.key === "Home") { event.preventDefault(); setFocusIndex(enabled[0] ?? 0); }
    else if (event.key === "End") { event.preventDefault(); setFocusIndex(enabled[enabled.length - 1] ?? 0); }
    else if (event.key === "Tab") setOpen(false);
  };

  return (
    <div className="menu" ref={root} onKeyDown={open ? onKeyDown : undefined}>
      <button
        ref={button}
        type="button"
        className={triggerClassName}
        aria-label={trigger ? undefined : label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => { setFocusIndex(enabled[0] ?? 0); setOpen((value) => !value); }}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            setFocusIndex(event.key === "ArrowDown" ? enabled[0] ?? 0 : enabled[enabled.length - 1] ?? 0);
            setOpen(true);
          }
        }}
      >
        {trigger ?? <Icon name="more" />}
      </button>
      {open ? (
        <div className={`menu__list menu__list--${align} menu__list--${placement}`} role="menu" id={id} aria-label={label}>
          {items.map((item, index) => (
            <button
              key={item.label}
              ref={(element) => { itemRefs.current[index] = element; }}
              type="button"
              role="menuitem"
              tabIndex={index === focusIndex ? 0 : -1}
              className={item.danger ? "menu__item menu__item--danger" : "menu__item"}
              disabled={item.disabled}
              onClick={() => { close(false); item.onSelect(); }}
            >
              {item.icon ? <Icon name={item.icon} size={16} /> : null}
              <span>{item.label}</span>
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}
