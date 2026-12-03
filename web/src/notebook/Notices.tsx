/** Banners (states the user must resolve) and notices (short messages that go away). */

import { X } from "lucide-react";
import { useEffect } from "react";
import type { Runtime } from "../protocol/types";
import type { Notice } from "../sync/client";
import { useClient } from "../sync/store";

const NOTICE_SECONDS = 10;

export function Banners({ runtime }: { runtime: Runtime }) {
  const client = useClient();
  return (
    <>
      {runtime.external_change && (
        <div className="banner" role="alert">
          <span className="banner-text">
            The file changed on disk since Quire opened it. Saving is paused until you choose.
          </span>
          <button className="btn btn--sm" onClick={() => client.reload()}>
            Reload from disk
          </button>
          <button className="btn btn--sm btn--ghost" onClick={() => void client.save(true)}>
            Overwrite the file
          </button>
        </div>
      )}
      {runtime.kernel.error !== null && (
        <div className="banner banner--bad" role="alert">
          <pre className="banner-text">{runtime.kernel.error}</pre>
          <button className="btn btn--sm" onClick={() => client.kernel("start")}>
            Try again
          </button>
        </div>
      )}
    </>
  );
}

function NoticeItem({ notice }: { notice: Notice }) {
  const client = useClient();
  useEffect(() => {
    const timer = setTimeout(() => client.dismiss(notice.id), NOTICE_SECONDS * 1000);
    return () => clearTimeout(timer);
  }, [client, notice.id]);
  return (
    <div className={`notice notice--${notice.kind}`} role={notice.kind === "error" ? "alert" : "status"}>
      <span>{notice.text}</span>
      <button className="icon-btn" aria-label="Dismiss" onClick={() => client.dismiss(notice.id)}>
        <X />
      </button>
    </div>
  );
}

export function Notices({ notices }: { notices: readonly Notice[] }) {
  if (notices.length === 0) return null;
  return (
    <div className="notices">
      {notices.map((notice) => (
        <NoticeItem key={notice.id} notice={notice} />
      ))}
    </div>
  );
}
