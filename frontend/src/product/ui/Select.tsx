import { useCallback, useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { Icon } from "./Icon";
import { Popover } from "./Popover";

export interface SelectOption<T extends string | number> {
  value: T;
  label: string;
  /** A second line or a right-aligned note (a model's size). */
  hint?: string;
  disabled?: boolean;
}

interface SelectProps<T extends string | number> {
  value: T;
  options: Array<SelectOption<T>>;
  onChange: (value: T) => void;
  /** Accessible name; pair with a visible label through `labelledBy` where there is one. */
  label: string;
  labelledBy?: string;
  id?: string;
  disabled?: boolean;
  className?: string;
  /** A short label shown in the trigger instead of the option's full label. */
  display?: (option: SelectOption<T> | undefined) => string;
}

/** A single-choice list box (the ARIA "select-only combobox" pattern), styled like every other menu. */
export function Select<T extends string | number>({ value, options, onChange, label, labelledBy, id, disabled = false, className = "", display }: SelectProps<T>) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const listId = useId();
  const button = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const typed = useRef({ text: "", at: 0 });
  const selectedIndex = Math.max(0, options.findIndex((option) => option.value === value));
  const selected = options[selectedIndex];

  const close = useCallback((restore = true) => {
    setOpen(false);
    if (restore) button.current?.focus();
  }, []);
  const openList = () => { setActive(selectedIndex); setOpen(true); };
  useEffect(() => {
    if (open) list.current?.querySelector<HTMLElement>(`[data-index="${active}"]`)?.scrollIntoView?.({ block: "nearest" });
  }, [open, active]);
  useEffect(() => { if (open) list.current?.focus({ preventScroll: true }); }, [open]);

  const choose = (index: number) => {
    const option = options[index];
    if (!option || option.disabled) return;
    close();
    if (option.value !== value) onChange(option.value);
  };
  const step = (from: number, delta: number) => {
    for (let index = from + delta; index >= 0 && index < options.length; index += delta) {
      if (!options[index]?.disabled) return index;
    }
    return from;
  };
  const typeahead = (key: string) => {
    const now = Date.now();
    typed.current = { text: (now - typed.current.at < 600 ? typed.current.text : "") + key.toLowerCase(), at: now };
    const match = options.findIndex((option) => !option.disabled && option.label.toLowerCase().startsWith(typed.current.text));
    return match;
  };
  const onListKey = (event: KeyboardEvent) => {
    if (event.key === "ArrowDown") { event.preventDefault(); setActive((index) => step(index, 1)); }
    else if (event.key === "ArrowUp") { event.preventDefault(); setActive((index) => step(index, -1)); }
    else if (event.key === "Home") { event.preventDefault(); setActive(step(-1, 1)); }
    else if (event.key === "End") { event.preventDefault(); setActive(step(options.length, -1)); }
    else if (event.key === "Enter" || event.key === " ") { event.preventDefault(); choose(active); }
    else if (event.key === "Tab") { close(false); }
    else if (event.key.length === 1) { const match = typeahead(event.key); if (match >= 0) setActive(match); }
  };
  const onButtonKey = (event: KeyboardEvent) => {
    if (["ArrowDown", "ArrowUp", "Enter", " "].includes(event.key)) { event.preventDefault(); openList(); }
    else if (event.key.length === 1 && /\S/.test(event.key)) {
      const match = typeahead(event.key);
      if (match >= 0 && options[match]?.value !== value) onChange(options[match]!.value);
    }
  };

  return (
    <>
      <button
        ref={button}
        id={id}
        type="button"
        role="combobox"
        className={`select${className ? ` ${className}` : ""}`}
        aria-label={labelledBy ? undefined : label}
        aria-labelledby={labelledBy}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        disabled={disabled}
        onClick={() => (open ? close(false) : openList())}
        onKeyDown={onButtonKey}
      >
        <span className="select__value">{display ? display(selected) : selected?.label ?? ""}</span>
        <Icon name="down" size={14} className="select__chevron" />
      </button>
      <Popover anchor={button} open={open} onClose={close} matchWidth className="select__list" surfaceRef={list}
        surface={{ role: "listbox", id: listId, tabIndex: -1, "aria-label": label, onKeyDown: onListKey,
          "aria-activedescendant": `${listId}-${active}` }}>
        {options.map((option, index) => (
          <div key={String(option.value)} id={`${listId}-${index}`} role="option" data-index={index}
            aria-selected={option.value === value} aria-disabled={option.disabled || undefined}
            className={`select__option${index === active ? " select__option--active" : ""}${option.disabled ? " select__option--disabled" : ""}`}
            onMouseEnter={() => { if (!option.disabled) setActive(index); }}
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => choose(index)}>
            <span className="select__tick" aria-hidden="true">{option.value === value ? <Icon name="check" size={14} /> : null}</span>
            <span className="select__label">{option.label}</span>
            {option.hint ? <span className="select__hint">{option.hint}</span> : null}
          </div>
        ))}
      </Popover>
    </>
  );
}
