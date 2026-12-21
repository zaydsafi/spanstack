// spanstack:generated sha256=d9520aad4da8b4afbf13b41ec04062115d10a21288335189b84c874cce409b0f — edit with care; regeneration refuses to overwrite manual edits without force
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
