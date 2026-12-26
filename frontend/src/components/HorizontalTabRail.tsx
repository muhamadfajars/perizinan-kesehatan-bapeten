import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';

export function HorizontalTabRail({
  ariaLabel,
  children,
}: {
  ariaLabel: string;
  children: ReactNode;
}) {
  const scrollerRef = useRef<HTMLDivElement>(null);
  const [canScrollLeft, setCanScrollLeft] = useState(false);
  const [canScrollRight, setCanScrollRight] = useState(false);

  const updateScrollState = useCallback(() => {
    const el = scrollerRef.current;
    if (!el) return;
    setCanScrollLeft(el.scrollLeft > 2);
    setCanScrollRight(el.scrollLeft + el.clientWidth < el.scrollWidth - 2);
  }, []);

  useEffect(() => {
    updateScrollState();
    const el = scrollerRef.current;
    if (!el) return;
    const observer = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(updateScrollState) : null;
    observer?.observe(el);
    window.addEventListener('resize', updateScrollState);
    return () => {
      observer?.disconnect();
      window.removeEventListener('resize', updateScrollState);
    };
  }, [updateScrollState, children]);

  const scrollByAmount = (direction: -1 | 1) => {
    const el = scrollerRef.current;
    if (!el) return;
    el.scrollBy({ left: direction * Math.max(220, el.clientWidth * 0.65), behavior: 'smooth' });
  };

  return (
    <div className="personnel-doc-tabs-shell">
      {canScrollLeft && (
        <button
          type="button"
          className="tab-scroll-btn tab-scroll-prev"
          aria-label="Geser tab ke kiri"
          onClick={() => scrollByAmount(-1)}
        >
          <ChevronLeft size={16} aria-hidden="true" />
        </button>
      )}
      <div
        ref={scrollerRef}
        className="personnel-doc-tabs"
        role="tablist"
        aria-orientation="horizontal"
        aria-label={ariaLabel}
        onScroll={updateScrollState}
      >
        {children}
      </div>
      {canScrollRight && (
        <button
          type="button"
          className="tab-scroll-btn tab-scroll-next"
          aria-label="Geser tab ke kanan"
          onClick={() => scrollByAmount(1)}
        >
          <ChevronRight size={16} aria-hidden="true" />
        </button>
      )}
    </div>
  );
}
