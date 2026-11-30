import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { TOUR_START_EVENT, TOUR_STEPS, TOUR_STORAGE_KEY } from "../tourSteps";

const CARD_WIDTH = 360;
const MARGIN = 12;
const FIND_TARGET_TIMEOUT_MS = 2000;

/** First-run walkthrough: spotlights one control at a time, navigating
 * between pages as it goes. Mounted once inside <Router> (App.jsx) so it
 * survives route changes; started automatically on a household's first
 * visit and on demand via the TOUR_START_EVENT window event (header
 * button, WIKI, first-run checklist).
 *
 * Deliberately dependency-free. A step whose target cannot be found (page
 * still loading, element only present while busy) shows a centred card
 * rather than failing, so a stale selector degrades the tour instead of
 * breaking it. */
export default function GuidedTour() {
  const navigate = useNavigate();
  const location = useLocation();
  const [index, setIndex] = useState(null); // null = not running
  const [rect, setRect] = useState(null);
  const cardRef = useRef(null);
  const [cardPos, setCardPos] = useState(null);
  const step = index !== null ? TOUR_STEPS[index] : null;

  const finish = useCallback(() => {
    try {
      localStorage.setItem(TOUR_STORAGE_KEY, "1");
    } catch {
      // Private mode etc.: the tour may auto-start again; harmless.
    }
    setIndex(null);
    setRect(null);
  }, []);

  // Start: on demand, or automatically once on a first visit.
  useEffect(() => {
    function start() {
      setIndex(0);
    }
    window.addEventListener(TOUR_START_EVENT, start);
    let timer;
    try {
      if (!localStorage.getItem(TOUR_STORAGE_KEY)) timer = setTimeout(start, 1200);
    } catch {
      // No storage: skip the auto-start rather than nagging every load.
    }
    return () => {
      window.removeEventListener(TOUR_START_EVENT, start);
      clearTimeout(timer);
    };
  }, []);

  // Navigate to the step's page.
  useEffect(() => {
    if (!step) return;
    if (step.route && location.pathname !== step.route) navigate(step.route);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [index]);

  // Find (and keep tracking) the target element. Pages are lazy-loaded, so
  // poll briefly for it to appear.
  useEffect(() => {
    if (!step) return undefined;
    setRect(null);
    if (!step.target) return undefined;
    let cancelled = false;
    const started = Date.now();
    function measure() {
      if (cancelled) return;
      const el = document.querySelector(step.target);
      if (el) {
        el.scrollIntoView({ block: "center", behavior: "smooth" });
        const r = el.getBoundingClientRect();
        setRect({ top: r.top, left: r.left, width: r.width, height: r.height });
      } else if (Date.now() - started < FIND_TARGET_TIMEOUT_MS) {
        setTimeout(measure, 150);
      }
    }
    measure();
    function reflow() {
      const el = document.querySelector(step.target);
      if (el) {
        const r = el.getBoundingClientRect();
        setRect({ top: r.top, left: r.left, width: r.width, height: r.height });
      }
    }
    window.addEventListener("resize", reflow);
    window.addEventListener("scroll", reflow, true);
    return () => {
      cancelled = true;
      window.removeEventListener("resize", reflow);
      window.removeEventListener("scroll", reflow, true);
    };
  }, [index, step]);

  // Place the card beside the spotlight, clamped to the viewport.
  useLayoutEffect(() => {
    if (!step) return;
    const h = cardRef.current?.offsetHeight || 200;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const width = Math.min(CARD_WIDTH, vw - 2 * MARGIN);
    if (!rect || vw < 600) {
      setCardPos(
        rect && vw < 600
          ? { left: MARGIN, top: Math.max(MARGIN, vh - h - MARGIN), width }
          : { left: (vw - width) / 2, top: Math.max(MARGIN, (vh - h) / 2), width }
      );
      return;
    }
    const below = rect.top + rect.height + MARGIN;
    const top = below + h < vh ? below : Math.max(MARGIN, rect.top - h - MARGIN);
    const left = Math.min(Math.max(MARGIN, rect.left), vw - width - MARGIN);
    setCardPos({ left, top, width });
  }, [rect, index, step]);

  // Keyboard: Esc leaves, arrows move.
  useEffect(() => {
    if (index === null) return undefined;
    function onKey(e) {
      if (e.key === "Escape") finish();
      else if (e.key === "ArrowRight") setIndex((i) => (i < TOUR_STEPS.length - 1 ? i + 1 : i));
      else if (e.key === "ArrowLeft") setIndex((i) => (i > 0 ? i - 1 : i));
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [index, finish]);

  if (!step) return null;
  const last = index === TOUR_STEPS.length - 1;

  return (
    <div className="tour-root" role="dialog" aria-modal="false" aria-label="Guided tour">
      {rect ? (
        <div
          className="tour-spotlight"
          style={{ top: rect.top - 6, left: rect.left - 6, width: rect.width + 12, height: rect.height + 12 }}
        />
      ) : (
        <div className="tour-dim" />
      )}
      <div ref={cardRef} className="tour-card" style={cardPos || { visibility: "hidden" }}>
        <p className="tour-progress">
          Step {index + 1} of {TOUR_STEPS.length}
        </p>
        <h3>{step.title}</h3>
        <p>{step.text}</p>
        {step.wiki && (
          <p>
            <Link to={`/wiki?entry=${step.wiki}`} className="btn-link" onClick={finish}>
              Learn more in the WIKI
            </Link>
          </p>
        )}
        <div className="tour-actions">
          <button type="button" className="btn-link" onClick={finish}>
            {last ? "Close" : "Skip tour"}
          </button>
          <span className="tour-actions-spacer" />
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            disabled={index === 0}
            onClick={() => setIndex((i) => i - 1)}
          >
            Back
          </button>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            onClick={() => (last ? finish() : setIndex((i) => i + 1))}
          >
            {last ? "Done" : "Next"}
          </button>
        </div>
      </div>
    </div>
  );
}
