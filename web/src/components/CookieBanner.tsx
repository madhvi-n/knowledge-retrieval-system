import { Link, useLocation } from "react-router-dom";

import { setChoice, useChoice } from "../consent";
import { usePrivacy } from "../privacy";

/**
 * Asks once, and only when analytics is configured. Accept and Decline look the same on purpose, and the page
 * works the same whichever is chosen. It does not trap focus or cover the page: it is a notice, not a dialog.
 */
export function CookieBanner() {
  const { analytics } = usePrivacy();
  const choice = useChoice();
  const { pathname } = useLocation();
  if (!analytics || choice !== null || pathname === "/cookies") return null;
  return (
    <section className="cookiebar" role="region" aria-labelledby="cookiebar-title">
      <div>
        <h2 id="cookiebar-title">Can we use analytics cookies?</h2>
        <p>
          They help us see which parts of Retriv are used and where people get stuck. Your questions, answers and
          anything you type are never recorded. Retriv works the same either way.{" "}
          <Link to="/cookies">Read the cookie policy</Link>.
        </p>
      </div>
      <div className="cookiebar-actions">
        <button className="btn" onClick={() => setChoice("declined")}>Decline</button>
        <button className="btn" onClick={() => setChoice("granted")}>Accept</button>
      </div>
    </section>
  );
}
