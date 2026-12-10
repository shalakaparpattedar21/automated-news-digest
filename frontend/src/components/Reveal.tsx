import type { ReactNode } from "react";
import AnimatedContent from "./reactbits/AnimatedContent/AnimatedContent";

/** Scroll reveal from React Bits (AnimatedContent). It skips the motion itself under prefers-reduced-motion. */
export default function Reveal({ children, delay = 0, className = "" }: { children: ReactNode; delay?: number; className?: string }) {
  return <AnimatedContent distance={24} duration={0.7} delay={delay} threshold={0.12} className={className}>{children}</AnimatedContent>;
}
