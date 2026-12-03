/** Files attached to a panel message: images and text files, read in the browser and sent with the question.
 * The limits are the server's (quire/agent/attachments.py); checking here says no before anything is sent. */

import type { Attachment } from "../protocol/types";

export const IMAGE_TYPES: readonly string[] = ["image/png", "image/jpeg", "image/gif", "image/webp"];
export const MAX_FILES = 5;
export const MAX_BYTES = 5 * 1024 * 1024;
export const MAX_TOTAL_BYTES = 10 * 1024 * 1024;

/** An attachment waiting in the message box. */
export interface Draft extends Attachment {
  id: number;
  size: number;
}

let nextId = 0;

export function isImage(mediaType: string): boolean {
  return IMAGE_TYPES.includes(mediaType);
}

function toBase64(bytes: Uint8Array): string {
  let binary = "";
  // In pieces: one call with a whole file as arguments is over the engine's argument limit.
  for (let start = 0; start < bytes.length; start += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(start, start + 0x8000));
  }
  return btoa(binary);
}

function isText(bytes: Uint8Array): boolean {
  try {
    return !new TextDecoder("utf-8", { fatal: true }).decode(bytes).includes("\u0000");
  } catch {
    return false;
  }
}

/** Reads a file for sending. When it cannot be attached, returns why, as a sentence for the user. */
export async function readAttachment(file: File, held: readonly Draft[]): Promise<Draft | string> {
  if (held.length >= MAX_FILES) return `At most ${MAX_FILES} files go with one message.`;
  if (file.size > MAX_BYTES) return `${file.name} is larger than 5 MB.`;
  const total = held.reduce((sum, draft) => sum + draft.size, file.size);
  if (total > MAX_TOTAL_BYTES) return "The attached files are larger than 10 MB together.";
  const bytes = new Uint8Array(await file.arrayBuffer());
  if (!isImage(file.type) && !isText(bytes)) {
    return `${file.name} is not an image (PNG, JPEG, GIF, WebP) or a text file.`;
  }
  return { id: nextId++, name: file.name, media_type: file.type, size: file.size, data: toBase64(bytes) };
}
