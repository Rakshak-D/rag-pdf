import { useEffect, useRef, type ReactNode } from "react";

interface DialogProps {
  open: boolean;
  title: string;
  onClose: () => void;
  children: ReactNode;
  actions: ReactNode;
  size?: "small" | "large" | "wide";
}

/** Modal dialog on the native <dialog> element: focus trap, Escape and inert background come from the browser. */
export function Dialog({ open, title, onClose, children, actions, size = "small" }: DialogProps) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    if (open && !element.open) {
      if (typeof element.showModal === "function") element.showModal();
      else element.setAttribute("open", "");
    } else if (!open && element.open) {
      if (typeof element.close === "function") element.close();
      else element.removeAttribute("open");
    }
  }, [open]);
  return (
    <dialog
      ref={ref}
      className={`dialog dialog--${size}`}
      aria-labelledby="dialog-title"
      onCancel={(event) => { event.preventDefault(); onClose(); }}
      onClick={(event) => { if (event.target === ref.current) onClose(); }}
    >
      {open ? (
        <div className="dialog__body">
          <h2 id="dialog-title" className="dialog__title">{title}</h2>
          <div className="dialog__content">{children}</div>
          {actions ? <div className="dialog__actions">{actions}</div> : null}
        </div>
      ) : null}
    </dialog>
  );
}

interface ConfirmProps {
  open: boolean;
  title: string;
  body: ReactNode;
  confirmLabel: string;
  danger?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

export function Confirm({ open, title, body, confirmLabel, danger = false, onConfirm, onCancel }: ConfirmProps) {
  return (
    <Dialog
      open={open}
      title={title}
      onClose={onCancel}
      actions={<>
        <button type="button" className="button button--ghost" onClick={onCancel}>Cancel</button>
        <button type="button" className={danger ? "button button--danger" : "button button--primary"} onClick={onConfirm} autoFocus>
          {confirmLabel}
        </button>
      </>}
    >
      {body}
    </Dialog>
  );
}
