import type { ReactNode } from "react";
import "./styles.css";

export default function Layout({ children }: { children: ReactNode }) {
  return <html lang="en"><body><header>Common UMS</header>{children}</body></html>;
}
