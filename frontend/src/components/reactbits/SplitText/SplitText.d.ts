// Type declarations for the unmodified React Bits SplitText.jsx (props actually used by this app are typed; the rest are optional).
import type { ComponentType } from "react";
export interface SplitTextProps {
  text: string; className?: string; delay?: number; duration?: number; ease?: string; splitType?: "chars" | "words" | "lines" | string;
  from?: Record<string, unknown>; to?: Record<string, unknown>; threshold?: number; rootMargin?: string; textAlign?: string; tag?: string;
  staggerFrom?: string; mask?: boolean; effect?: string; trigger?: string; loop?: boolean; loopDelay?: number; hoverEffect?: string;
  color?: string; accentColor?: string; onLetterAnimationComplete?: () => void;
}
declare const SplitText: ComponentType<SplitTextProps>;
export default SplitText;
