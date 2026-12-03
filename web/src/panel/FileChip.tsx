/** One attached file: in the message box before it is sent (with a preview and a remove button), and in
 * the timeline afterwards (name and size only: Quire does not keep the file). */

import { FileText, Image, X } from "lucide-react";
import { isImage } from "../lib/attachments";
import { formatBytes } from "../lib/format";

interface FileChipProps {
  name: string;
  mediaType: string;
  size: number;
  /** Base64 of an image still in the message box: shown as a thumbnail. */
  preview?: string;
  onRemove?: () => void;
}

export function FileChip({ name, mediaType, size, preview, onRemove }: FileChipProps) {
  const image = isImage(mediaType);
  return (
    <span className="file-chip" title={name}>
      {image && preview !== undefined ? (
        <img src={`data:${mediaType};base64,${preview}`} alt="" />
      ) : image ? (
        <Image />
      ) : (
        <FileText />
      )}
      <span className="name">{name}</span>
      <span className="size">{formatBytes(size)}</span>
      {onRemove !== undefined && (
        <button aria-label={`Remove ${name}`} onClick={onRemove}>
          <X />
        </button>
      )}
    </span>
  );
}
