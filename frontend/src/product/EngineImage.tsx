import { useEffect, useState, type ImgHTMLAttributes } from "react";
import { engineFetch, hosted } from "./engine";

export function EngineImage({ src, ...props }: ImgHTMLAttributes<HTMLImageElement>) {
  const [image, setImage] = useState<{ path: string; url: string }>();
  useEffect(() => {
    if (!hosted || !src) return;
    const controller = new AbortController();
    let url = "";
    void engineFetch(src, { signal: controller.signal }).then(async response => {
      if (!response.ok) throw new Error();
      const blob = await response.blob();
      if (!controller.signal.aborted) {
        url = URL.createObjectURL(blob);
        setImage({ path: src, url });
      }
    }).catch(() => {
      if (!controller.signal.aborted) setImage({ path: src, url: "data:," });
    });
    return () => { controller.abort(); if (url) URL.revokeObjectURL(url); };
  }, [src]);
  return <img {...props} src={hosted ? (image?.path === src ? image?.url : undefined) : src} />;
}
