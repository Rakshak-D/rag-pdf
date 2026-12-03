import { useEffect, useRef, useState } from "react";

/** A title that, when it changes after it was first shown (a conversation being named), writes itself
 *  in letter by letter under a passing highlighter. The first render is plain text. */
export function AnimatedTitle({ text, className = "", fresh = false }: { text: string; className?: string; fresh?: boolean }) {
  const previous = useRef<string | null>(fresh ? null : text);
  const [play, setPlay] = useState(fresh ? 1 : 0);
  useEffect(() => {
    if (previous.current !== null && previous.current !== text) setPlay((value) => value + 1);
    previous.current = text;
  }, [text]);
  if (!play) return <span className={className}>{text}</span>;
  const letters = Array.from(text.slice(0, 60));
  return (
    <span key={play} className={`retitle${className ? ` ${className}` : ""}`} aria-label={text}>
      <span className="retitle__text" aria-hidden="true">
        {letters.map((letter, index) => (
          <span key={index} style={{ animationDelay: `${Math.min(index, 40) * 18}ms` }}>{letter}</span>
        ))}
        {text.length > 60 ? text.slice(60) : null}
      </span>
    </span>
  );
}
