import { useEffect, useState, type ReactNode } from "react";

const SKY = "linear-gradient(#1b2550, #5a3154 68%, #171125)";
/** A still from the video, or a quiet evening sky when there is none, with the subtitle on top. */
export function Frame({ requestId, at, children, className = "rounded-card" }: { requestId: number | null; at: number | null; children?: ReactNode; className?: string }) {
  const src = requestId && at !== null ? `/api/requests/${requestId}/frame?at=${Math.max(0, Math.round(at))}` : null;
  const [shown, setShown] = useState<string | null>(null);
  // swap only once the next picture has arrived, so the frame never flashes empty
  useEffect(() => {
    if (!src) return setShown(null);
    let live = true;
    const img = new Image();
    img.onload = () => { if (live) setShown(src); };
    img.onerror = () => { if (live) setShown(null); };
    img.src = src;
    return () => { live = false; };
  }, [src]);
  return (
    <div className={`@container relative aspect-video w-full overflow-hidden ${className}`} style={{ background: SKY }}>
      {shown && <img src={shown} alt="" className="absolute inset-0 h-full w-full object-cover" />}
      <div className="absolute inset-x-[5%] bottom-[6%] text-center">{children}</div>
    </div>
  );
}
export const SubText = ({ text, lang, rtl }: { text: string; lang: string; rtl: boolean }) => (
  <span dir={rtl ? "rtl" : "ltr"} lang={lang} className="sub inline-block text-[clamp(18px,4.4cqw,38px)]">{text.replace(/<\/?[ibu]>/gi, "")}</span>
);
