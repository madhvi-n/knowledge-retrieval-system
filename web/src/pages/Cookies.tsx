import { Link } from "react-router-dom";

import { setChoice, useChoice } from "../consent";
import { usePrivacy } from "../privacy";
import { useTitle } from "../title";

/** The cookie policy. Public, so it can be read before signing in. */
export function Cookies() {
  useTitle("Cookie policy");
  const { analytics, organisation, contact, policy } = usePrivacy();
  const choice = useChoice();
  const where = analytics ? new URL(analytics.host).hostname : null;

  return (
    <div className="page-pad policy">
      <p><Link to="/login">← Back to Retriv</Link></p>
      <h1>Cookie policy</h1>
      <p className="muted">{policy.updated && `Last updated ${policy.updated}`}</p>
      <p>
        Cookies are small files a website stores in your browser. Retriv uses as few as it can. This page says which,
        why, for how long, and how to change your mind.
      </p>

      <h2>Cookies we always use</h2>
      <p>These are needed for the site to work, so they do not need your permission.</p>
      <div className="tablewrap">
        <table className="table">
          <thead>
            <tr><th>Name</th><th>What it does</th><th>How long it lasts</th></tr>
          </thead>
          <tbody>
            <tr>
              <td><code>retriv_session</code></td>
              <td>Keeps you signed in. It is not readable by scripts on the page and is only sent to this site.</td>
              <td>Until you sign out, after 8 hours without use, or after 7 days, whichever comes first</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p>
        Your browser also remembers two choices on this device, without sending them anywhere: your light or dark
        theme (<code>retriv.theme</code>) and your answer on this page (<code>retriv.cookie-choice</code>).
      </p>

      <h2>Analytics cookies (only if you accept)</h2>
      {analytics ? (
        <>
          <p>
            If you accept, we use PostHog, a product analytics service, to see how Retriv is used so we can improve it.
            Your browser then talks to <code>{where}</code> and stores the following.
          </p>
          <div className="tablewrap">
            <table className="table">
              <thead>
                <tr><th>Name</th><th>What it does</th><th>How long it lasts</th></tr>
              </thead>
              <tbody>
                <tr>
                  <td><code>ph_…_posthog</code> (a cookie and a stored entry)</td>
                  <td>Gives your browser a random identifier so visits can be grouped. It does not contain your name or email.</td>
                  <td>Up to 1 year</td>
                </tr>
              </tbody>
            </table>
          </div>
          <h3>What is recorded</h3>
          <ul>
            <li>Which pages you open and how long you stay.</li>
            <li>When you ask a question, open a source, rate an answer, upload a file or change which collections you search. Only counts and a thumbs rating are kept, never what you wrote.</li>
            <li>A replay of how you use the pages. <b>Everything you type, and the text of questions and answers, is masked</b> and is not recorded.</li>
            <li>Ordinary details your browser sends to any website: its type, screen size and network address.</li>
          </ul>
          <p>If your browser sends a "Do Not Track" signal, we honour it and record nothing.</p>
        </>
      ) : (
        <p>This site is not set up to use analytics, so it does not use analytics cookies.</p>
      )}

      <h2>Your choice</h2>
      {analytics ? (
        <>
          <p role="status">
            {choice === "granted" && "You have accepted analytics cookies."}
            {choice === "declined" && "You have declined analytics cookies."}
            {choice === null && "You have not chosen yet."}
          </p>
          <div className="cookiebar-actions inline">
            <button className="btn" onClick={() => setChoice("declined")} aria-pressed={choice === "declined"}>Decline</button>
            <button className="btn" onClick={() => setChoice("granted")} aria-pressed={choice === "granted"}>Accept</button>
          </div>
          <p>
            You can change this at any time, here or from <b>Cookie settings</b> in the menu. Declining or withdrawing
            switches analytics off straight away and removes its cookies and stored data from this browser.
          </p>
        </>
      ) : (
        <p>There is nothing to choose.</p>
      )}

      <h2>Who is responsible</h2>
      <p>
        {organisation ? <>{organisation} runs this site and decides how this information is used.</> : "Whoever runs this Retriv site decides how this information is used."}{" "}
        {contact ? <>Questions about this policy or your data: {contact}.</> : "Ask them if you have questions about this policy or your data."}
      </p>
    </div>
  );
}
