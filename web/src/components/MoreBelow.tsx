/** The foot of a scrolling card: a soft fade and a button that brings the rest into view. */
export default function MoreBelow({ onClick }: { onClick: () => void }) {
  return (
    <div className="more-below">
      <button type="button" className="more-below-btn" onClick={onClick}>
        Další
        <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
          <path d="M6 2v8M2.5 6.5 6 10l3.5-3.5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>
    </div>
  );
}
