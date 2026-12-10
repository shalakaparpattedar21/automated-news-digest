import type { ComponentType, CSSProperties, ReactNode } from "react";
export interface AnimatedContentProps {
  children?: ReactNode; container?: unknown; distance?: number; direction?: string; reverse?: boolean; duration?: number; ease?: string;
  initialOpacity?: number; animateOpacity?: boolean; scale?: number; blur?: number; rotate?: number; tilt?: number; wipe?: string;
  threshold?: number; delay?: number; stagger?: number; staggerFrom?: string; trigger?: string; once?: boolean; scrub?: boolean;
  className?: string; style?: CSSProperties; onStart?: () => void; onComplete?: () => void;
}
declare const AnimatedContent: ComponentType<AnimatedContentProps>;
export default AnimatedContent;
