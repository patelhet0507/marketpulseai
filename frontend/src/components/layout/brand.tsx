export function BrandMark({ className = "h-6 w-6" }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={className} role="img" aria-label="MarketPulse AI">
      <rect x="1" y="1" width="30" height="30" rx="8" fill="#0f182a" stroke="#24334f" />
      <path
        d="M5 20.5h4.2l2.6-8 3.4 12 3.1-16 2.9 12h5.8"
        fill="none"
        stroke="#4f8cff"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle cx="26" cy="20.5" r="1.6" fill="#2fd6a0" />
    </svg>
  );
}
