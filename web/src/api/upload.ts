import { csrfToken, errorFrom } from "./client";
import type { UploadResult } from "./types";

export const MAX_FILES = 20;
export const MAX_MB = 25;

/** Sends files to a collection, reporting how much has gone (0 to 1) as it goes. Uses XMLHttpRequest because fetch cannot report upload progress. */
export function uploadFiles(collectionId: string, files: File[], onProgress: (fraction: number) => void): Promise<UploadResult[]> {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    files.forEach((f) => form.append("files", f, f.name));
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/collections/${collectionId}/documents`);
    xhr.setRequestHeader("X-CSRF-Token", csrfToken());
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onerror = () => reject(new Error("Can't reach the server. Check your connection and try again."));
    xhr.onload = async () => {
      const res = new Response(xhr.responseText, { status: xhr.status });
      if (xhr.status >= 200 && xhr.status < 300) resolve(JSON.parse(xhr.responseText) as UploadResult[]);
      else reject(await errorFrom(res));
    };
    xhr.send(form);
  });
}

/** Replaces a document's file with a new version. */
export async function replaceFile(documentId: string, file: File): Promise<UploadResult> {
  const form = new FormData();
  form.append("file", file, file.name);
  const res = await fetch(`/api/documents/${documentId}`, { method: "PUT", headers: { "X-CSRF-Token": csrfToken() }, body: form, credentials: "same-origin" });
  if (!res.ok) throw await errorFrom(res);
  return (await res.json()) as UploadResult;
}
