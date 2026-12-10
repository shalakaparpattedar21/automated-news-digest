import { Link } from "react-router-dom";
import { ArrowRight, Briefcase, Building2, Coins, Download, FileText, Sparkles } from "lucide-react";
import Logo from "../components/Logo";
import FlowVisual from "../components/FlowVisual";
import Reveal from "../components/Reveal";
import SplitText from "../components/reactbits/SplitText/SplitText";

const CATEGORIES = [
  { icon: Coins, title: "Fundraising", text: "Funding rounds, investors and capital raised." },
  { icon: Briefcase, title: "Talent & Leadership", text: "Executive appointments and key leadership changes." },
  { icon: Download, title: "Startup Hiring", text: "Hiring announcements and notable open roles." },
  { icon: Building2, title: "Company Spotlight", text: "Interesting startups, their products and market relevance." },
];

const STAGES = [
  { n: "01", name: "Ingest", icon: Download, text: "Startup news is collected from RSS, Atom and web sources. Articles are cleaned, their links normalised, and near-identical stories from different outlets are grouped together so each development appears once." },
  { n: "02", name: "Understand", icon: Sparkles, text: "A language model reads each story and fills in a fixed structure: who, what, how much. Every value is then checked against the article text, and anything that can't be found there is flagged for review." },
  { n: "03", name: "Publish", icon: FileText, text: "Stories are ranked, split into four sections and published as a readable newsletter and a structured edition, stored so the latest one is always available." },
];

export default function Landing() {
  return (
    <div className="min-h-screen">
      <header className="mx-auto flex max-w-6xl items-center justify-between px-5 py-5 sm:px-8">
        <Logo />
        <nav aria-label="Main" className="flex items-center gap-5 text-sm">
          <a href="#how-it-works" className="hidden text-ink-soft hover:text-ink sm:inline">How it works</a>
          <Link to="/pipeline" className="hidden text-ink-soft hover:text-ink sm:inline">About the pipeline</Link>
          <Link to="/overview" className="rounded-lg bg-ink px-4 py-2 font-medium text-paper hover:bg-ink-soft">Open the digest</Link>
        </nav>
      </header>

      <section className="mx-auto grid max-w-6xl items-center gap-10 px-5 pb-16 pt-10 sm:px-8 lg:grid-cols-[1.1fr_1fr] lg:pb-24 lg:pt-16">
        <div>
          <p className="text-xs font-semibold uppercase tracking-[0.12em] text-accent">The signals shaping tomorrow's startups</p>
          <SplitText tag="h1" text="Stay ahead of the startup ecosystem." splitType="words" textAlign="left" delay={70} duration={0.9}
            className="font-display mt-4 text-[2.4rem] font-semibold leading-[1.08] text-ink sm:text-[3.2rem]" />
          <p className="mt-5 max-w-xl text-[1.05rem] leading-relaxed text-ink-soft">
            One intelligent digest for the funding rounds, leadership moves, hiring signals and companies shaping the startup landscape.
          </p>
          <div className="mt-8 flex flex-wrap gap-3">
            <Link to="/overview" className="inline-flex items-center gap-2 rounded-lg bg-ink px-5 py-3 text-sm font-medium text-paper hover:bg-ink-soft">Explore the Digest <ArrowRight className="h-4 w-4" aria-hidden="true" /></Link>
            <a href="#how-it-works" className="inline-flex items-center rounded-lg border border-line-strong bg-paper px-5 py-3 text-sm font-medium text-ink hover:border-ink">How It Works</a>
          </div>
        </div>
        <Reveal><FlowVisual className="mx-auto w-full max-w-[520px]" /></Reveal>
      </section>

      <section className="border-y border-line bg-paper">
        <div className="mx-auto max-w-6xl px-5 py-16 sm:px-8">
          <Reveal><h2 className="font-display text-2xl font-semibold sm:text-3xl">Four sections, one digest</h2>
            <p className="mt-2 max-w-xl text-ink-soft">Every story is placed in exactly one of four sections.</p></Reveal>
          <div className="mt-10 grid gap-x-10 gap-y-8 sm:grid-cols-2 lg:grid-cols-4">
            {CATEGORIES.map((c, i) => (
              <Reveal key={c.title} delay={i * 0.06}>
                <c.icon className="h-5 w-5 text-accent" aria-hidden="true" />
                <h3 className="mt-3 font-semibold">{c.title}</h3>
                <p className="mt-1.5 text-sm leading-relaxed text-ink-soft">{c.text}</p>
              </Reveal>
            ))}
          </div>
        </div>
      </section>

      <section id="how-it-works" className="mx-auto max-w-6xl scroll-mt-6 px-5 py-16 sm:px-8 lg:py-24">
        <Reveal><h2 className="font-display text-2xl font-semibold sm:text-3xl">How it works</h2>
          <p className="mt-2 max-w-xl text-ink-soft">Three stages, from raw articles to a published edition.</p></Reveal>
        <ol className="mt-10 grid gap-8 lg:grid-cols-3">
          {STAGES.map((s, i) => (
            <li key={s.name}>
              <Reveal delay={i * 0.08}>
                <div className="flex items-center gap-3">
                  <span className="font-display text-3xl text-line-strong tabular-nums">{s.n}</span>
                  <span className="text-xs font-semibold uppercase tracking-[0.12em] text-accent">{s.name}</span>
                  {i < STAGES.length - 1 && <ArrowRight className="hidden h-4 w-4 text-line-strong lg:block" aria-hidden="true" />}
                </div>
                <p className="mt-3 leading-relaxed text-ink-soft">{s.text}</p>
              </Reveal>
            </li>
          ))}
        </ol>
        <p className="mt-8 text-sm text-muted">Every extracted value is checked against the article it came from. That shows whether the article says it, not whether the article is right. <Link to="/pipeline" className="text-accent underline-offset-2 hover:underline">Read the details</Link>.</p>
      </section>

      <section className="border-t border-line bg-ink text-paper">
        <div className="mx-auto flex max-w-6xl flex-col items-start justify-between gap-6 px-5 py-14 sm:px-8 md:flex-row md:items-center">
          <div><h2 className="font-display text-2xl font-semibold sm:text-3xl">Read the latest edition</h2>
            <p className="mt-2 max-w-md text-paper/70">Ranked stories in four sections, each linked to its original sources.</p></div>
          <Link to="/overview" className="inline-flex items-center gap-2 rounded-lg bg-paper px-5 py-3 text-sm font-medium text-ink hover:bg-ivory">Explore the latest edition <ArrowRight className="h-4 w-4" aria-hidden="true" /></Link>
        </div>
      </section>
      <footer className="px-5 py-6 text-center text-xs text-muted">Startup Signal · a demonstration frontend for an automated news digest pipeline</footer>
    </div>
  );
}
