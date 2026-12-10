/** Decorative: many sources flowing through a filter into one curated digest. No data, no claims. */
export default function FlowVisual({ className = "" }: { className?: string }) {
  const ys = [40, 90, 140, 190, 240];
  const sections = ["Fundraising", "Talent & Leadership", "Startup Hiring", "Company Spotlight"];
  return (
    <svg viewBox="0 0 520 280" role="img" aria-label="Illustration: articles from many sources flow through a filter into one digest with four sections" className={className}>
      {ys.map((y) => (
        <g key={y}>
          <rect x="6" y={y - 13} width="64" height="26" rx="6" fill="#fffdf9" stroke="#d6cfbf" />
          <line x1="16" y1={y - 3} x2="52" y2={y - 3} stroke="#d6cfbf" strokeWidth="2" strokeLinecap="round" />
          <line x1="16" y1={y + 5} x2="38" y2={y + 5} stroke="#e8e2d6" strokeWidth="2" strokeLinecap="round" />
          <path d={`M70 ${y} C 130 ${y}, 150 140, 205 140`} fill="none" stroke="#0f766e" strokeOpacity="0.55" strokeWidth="1.6" className="flow-line" />
        </g>
      ))}
      <circle cx="222" cy="140" r="17" fill="#e5f1ef" stroke="#0f766e" strokeWidth="1.5" />
      <path d="M213 140h18M219 133l-6 7 6 7" fill="none" stroke="#0f766e" strokeWidth="0" />
      <path d="M214 134h16l-6 7v7l-4-2v-5z" fill="#0f766e" />
      <path d="M239 140 H 300" stroke="#0f766e" strokeWidth="1.8" className="flow-line" />
      <rect x="300" y="38" width="210" height="204" rx="12" fill="#fffdf9" stroke="#d6cfbf" />
      <rect x="318" y="58" width="90" height="10" rx="3" fill="#14213d" />
      <line x1="318" y1="78" x2="440" y2="78" stroke="#e8e2d6" strokeWidth="2" />
      {sections.map((t, i) => (
        <g key={t} transform={`translate(318 ${100 + i * 34})`}>
          <rect width="6" height="6" y="3" rx="1.5" fill="#0f766e" />
          <text x="16" y="10" fontSize="11.5" fill="#3b4660" fontFamily="Inter, sans-serif">{t}</text>
          <line x1="16" y1="19" x2="150" y2="19" stroke="#e8e2d6" strokeWidth="2" strokeLinecap="round" />
        </g>
      ))}
    </svg>
  );
}
