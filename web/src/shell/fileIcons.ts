/** The icon of each kind of file that is not a notebook, in the tree and on its tab. */

import { FileCode, FileIcon, FileImage, FileText, type LucideIcon } from "lucide-react";
import type { FileIconKind } from "./fileKinds";

export const FILE_ICONS: Record<FileIconKind, LucideIcon> = {
  text: FileText,
  code: FileCode,
  image: FileImage,
  other: FileIcon,
};
