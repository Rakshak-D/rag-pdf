import { engineFetch, hosted } from "../engine";
export async function download(url: string): Promise<void> {
  let name = "";
  if (hosted) {
    const response = await engineFetch(url);
    if (!response.ok) return;
    name = response.headers.get("content-disposition")?.match(/filename="([^"]+)"/i)?.[1] ?? "export";
    url = URL.createObjectURL(await response.blob());
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  }
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.rel = "noopener";
  document.body.append(link);
  link.click();
  link.remove();
}
