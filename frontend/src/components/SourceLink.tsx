import { ExternalLink } from "lucide-react";
import { hostname, isSafeUrl } from "../lib/format";

/** External link that opens in a new tab without leaking the opener. Non-http(s) URLs render as plain text. */
export default function SourceLink({ url, className = "" }: { url: string; className?: string }) {
  if (!isSafeUrl(url)) return <span className={`text-muted ${className}`}>{url}</span>;
  return (
    <a href={url} target="_blank" rel="noopener noreferrer nofollow" title={url}
       className={`inline-flex items-center gap-1 text-accent underline-offset-2 hover:text-accent-strong hover:underline ${className}`}>
      {hostname(url)} <ExternalLink className="h-3 w-3" aria-hidden="true" />
    </a>
  );
}
