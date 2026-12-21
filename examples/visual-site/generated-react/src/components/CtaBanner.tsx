// spanstack:generated sha256=03ffefedeacdabf4e53cf532f0f02a2215bf2965166c84fb5b0737ac92bdc209 — edit with care; regeneration refuses to overwrite manual edits without force
import type { ReactNode } from "react";

export interface CtaBannerProps {
  title?: string;
  action?: string;
  children?: ReactNode;
}

export default function CtaBanner(props: CtaBannerProps) {
  const { children } = props;
  return (
    <section className="ss-section ss-node-n-051">
      <div className="ss-container ss-node-n-052">
        <h2 className="ss-heading">{props.title}</h2>
        {children}
        <a className="ss-button ss-button-primary" href="/login">{props.action}</a>
      </div>
    </section>
  );
}
