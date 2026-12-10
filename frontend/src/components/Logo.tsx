import { Link } from "react-router-dom";

export function LogoMark({ className = "h-7 w-7" }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={className} aria-hidden="true">
      <rect width="32" height="32" rx="7" fill="#14213d" />
      <path d="M7 21c4 0 5-10 9-10s5 10 9 10" fill="none" stroke="#5eead4" strokeWidth="2.4" strokeLinecap="round" />
    </svg>
  );
}

export default function Logo({ to = "/" }: { to?: string }) {
  return (
    <Link to={to} className="flex items-center gap-2.5 rounded-md" aria-label="Startup Signal home">
      <LogoMark />
      <span className="font-display text-[1.15rem] font-semibold text-ink">Startup Signal</span>
    </Link>
  );
}
