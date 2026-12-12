import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { BookOpen, GitBranch, LayoutGrid, Menu, Newspaper, X } from "lucide-react";
import { useEdition } from "../context/EditionContext";
import { formatDate } from "../lib/format";
import Logo from "./Logo";
import GenerateButton from "./GenerateButton";
import StoryDialog from "./StoryDialog";
import Toast from "./Toast";
import { FlaskConical } from "lucide-react";

const NAV = [
  { to: "/overview", label: "Overview", icon: LayoutGrid },
  { to: "/feed", label: "News Feed", icon: Newspaper },
  { to: "/categories", label: "Categories", icon: BookOpen },
  { to: "/pipeline", label: "About the Pipeline", icon: GitBranch },
];

function NavList({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <nav aria-label="Main" className="flex flex-col gap-1">
      {NAV.map(({ to, label, icon: Icon }) => (
        <NavLink key={to} to={to} onClick={onNavigate}
          className={({ isActive }) => `flex items-center gap-3 rounded-lg px-3 py-2 text-sm transition-colors ${isActive ? "bg-accent-soft font-medium text-accent-strong" : "text-ink-soft hover:bg-ivory hover:text-ink"}`}>
          <Icon className="h-4 w-4" aria-hidden="true" /> {label}
        </NavLink>
      ))}
    </nav>
  );
}

export default function AppShell() {
  const { edition } = useEdition();
  const [open, setOpen] = useState(false);
  const { pathname } = useLocation();
  useEffect(() => setOpen(false), [pathname]);

  return (
    <div className="min-h-screen lg:grid lg:grid-cols-[256px_minmax(0,1fr)]">
      <aside className="sticky top-0 hidden h-screen flex-col border-r border-line bg-paper px-5 py-6 lg:flex">
        <Logo />
        <div className="mt-8"><NavList /></div>
        <div className="mt-auto space-y-3">
          {edition && <p className="text-xs leading-relaxed text-muted">Latest edition<br /><span className="text-ink-soft">{formatDate(edition.generated_at, true)}</span></p>}
          <GenerateButton className="w-full" />
        </div>
      </aside>

      <div className="min-w-0">
        <header className="sticky top-0 z-30 border-b border-line bg-paper/95 backdrop-blur lg:hidden">
          <div className="flex items-center justify-between px-4 py-3">
            <Logo />
            <button type="button" onClick={() => setOpen((v) => !v)} aria-expanded={open} aria-controls="mobile-menu" aria-label={open ? "Close menu" : "Open menu"} className="rounded-md p-2 text-ink hover:bg-ivory">
              {open ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
            </button>
          </div>
          {open && (
            <div id="mobile-menu" className="space-y-4 border-t border-line px-4 py-4">
              <NavList onNavigate={() => setOpen(false)} />
              <GenerateButton className="w-full" />
            </div>
          )}
        </header>

        {edition && edition.mode !== "live" && (
          <div role="note" className="border-b border-line bg-amber-soft px-5 py-2.5 text-center text-sm text-amber sm:px-8">
            <FlaskConical className="mr-1.5 inline h-4 w-4 align-[-2px]" aria-hidden="true" />
            {edition.mode === "fixture" ? "Synthetic demo data, not live news. Companies, people and links here are invented." : "This edition was built from an imported file, not a live run."}
          </div>
        )}
        <main className="mx-auto w-full max-w-5xl px-5 py-8 sm:px-8 lg:py-12">
          <Outlet />
        </main>
      </div>
      {edition && <StoryDialog edition={edition} />}
      <Toast />
    </div>
  );
}
