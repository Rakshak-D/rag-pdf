import type { ReactNode } from "react";

/** The top of every workspace, on every sheet: where you are, what it holds, and what you can do here. */
export function Header({ title, meta, back, actions, children, className = "" }: {
  title: ReactNode; meta?: ReactNode; back?: ReactNode; actions?: ReactNode; children?: ReactNode; className?: string;
}) {
  return (
    <header className={`head${className ? ` ${className}` : ""}`}>
      {back}
      <div className="head__titles">
        <h1 className="head__title">{title}</h1>
        {meta ? <p className="head__meta">{meta}</p> : null}
      </div>
      {children ? <div className="head__center">{children}</div> : <span className="head__spacer" />}
      {actions ? <div className="head__actions">{actions}</div> : null}
    </header>
  );
}
