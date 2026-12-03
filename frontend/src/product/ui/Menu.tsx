import { useCallback, useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { Icon, type IconName } from "./Icon";
import { Popover, type Align, type Placement } from "./Popover";

export interface MenuItem {
  label: string;
  icon?: IconName;
  onSelect: () => void;
  danger?: boolean;
  disabled?: boolean;
  /** Secondary text on the right: a shortcut, a size. */
  hint?: string;
  /** Shows a check (choices such as the chat model). */
  checked?: boolean;
  /** Draw a divider before this item. */
  divider?: boolean;
}

interface MenuProps {
  label: string;
  items: MenuItem[];
  trigger?: ReactNode;
  triggerClassName?: string;
  align?: Align;
  placement?: Placement;
  /** Tooltip for the trigger. */
  tip?: string;
  disabled?: boolean;
  /** A heading inside the menu (for example "Chat model"). */
  heading?: string;
}

/** A button-triggered menu following the WAI-ARIA menu button pattern. */
export function Menu({ label, items, trigger, triggerClassName = "icon-button", align = "end", placement = "below", tip, disabled = false, heading }: MenuProps) {
  const [open, setOpen] = useState(false);
  const [focusIndex, setFocusIndex] = useState(0);
  const id = useId();
  const button = useRef<HTMLButtonElement>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const typed = useRef({ text: "", at: 0 });

  useEffect(() => {
    if (open) itemRefs.current[focusIndex]?.focus({ preventScroll: true });
  }, [open, focusIndex]);

  const enabled = items.map((item, index) => (item.disabled ? -1 : index)).filter((index) => index >= 0);
  const move = (delta: number) => {
    if (!enabled.length) return;
    const position = enabled.indexOf(focusIndex);
    setFocusIndex(enabled[(position + delta + enabled.length) % enabled.length] ?? 0);
  };
  const close = useCallback((restore = true) => {
    setOpen(false);
    if (restore) button.current?.focus();
  }, []);
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === "ArrowDown") { event.preventDefault(); move(1); }
    else if (event.key === "ArrowUp") { event.preventDefault(); move(-1); }
    else if (event.key === "Home") { event.preventDefault(); setFocusIndex(enabled[0] ?? 0); }
    else if (event.key === "End") { event.preventDefault(); setFocusIndex(enabled[enabled.length - 1] ?? 0); }
    else if (event.key === "Tab") { event.preventDefault(); close(); }
    else if (event.key.length === 1 && /\S/.test(event.key)) {
      // Type the first letters of an item to move to it.
      const now = Date.now();
      typed.current = { text: (now - typed.current.at < 600 ? typed.current.text : "") + event.key.toLowerCase(), at: now };
      const match = enabled.find((index) => items[index]?.label.toLowerCase().startsWith(typed.current.text));
      if (match !== undefined) setFocusIndex(match);
    }
  };

  return (
    <div className="menu">
      <button
        ref={button}
        type="button"
        className={triggerClassName}
        aria-label={label}
        data-tip={tip}
        disabled={disabled}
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
      <Popover anchor={button} open={open} onClose={close} placement={placement} align={align} className="menu__list"
        surface={{ role: "menu", id, "aria-label": label, onKeyDown }}>
        {heading ? <div className="menu__heading" role="presentation">{heading}</div> : null}
        {items.map((item, index) => (
          <div key={item.label} role="none" className={item.divider ? "menu__group menu__group--divided" : "menu__group"}>
            <button
              ref={(element) => { itemRefs.current[index] = element; }}
              type="button"
              role={item.checked === undefined ? "menuitem" : "menuitemradio"}
              aria-checked={item.checked === undefined ? undefined : item.checked}
              tabIndex={index === focusIndex ? 0 : -1}
              className={item.danger ? "menu__item menu__item--danger" : "menu__item"}
              disabled={item.disabled}
              onMouseEnter={() => { if (!item.disabled) setFocusIndex(index); }}
              onClick={() => { close(false); item.onSelect(); }}
            >
              {item.checked !== undefined ? <span className="menu__check" aria-hidden="true">{item.checked ? <Icon name="check" size={14} /> : null}</span>
                : item.icon ? <Icon name={item.icon} size={16} /> : null}
              <span className="menu__label">{item.label}</span>
              {item.hint ? <span className="menu__hint">{item.hint}</span> : null}
            </button>
          </div>
        ))}
      </Popover>
    </div>
  );
}
