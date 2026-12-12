import { lazy, Suspense } from "react";
import { BrowserRouter, Navigate, Route, Routes, useParams } from "react-router-dom";

import { AuthProvider } from "./auth";
import { CookieBanner } from "./components/CookieBanner";
import { Shell } from "./components/Shell";
import { Login } from "./pages/Login";
import { PrivacyProvider } from "./privacy";
import { SetPassword } from "./pages/SetPassword";
import { SetupLink } from "./pages/SetupLink";

// The Ask page brings the Markdown renderer with it, so it loads on demand.
const Ask = lazy(() => import("./pages/ask/Ask").then((m) => ({ default: m.Ask })));

const Documents = lazy(() => import("./pages/documents/Documents").then((m) => ({ default: m.Documents })));
const DocumentDetail = lazy(() => import("./pages/documents/DocumentDetail").then((m) => ({ default: m.DocumentDetail })));
const Settings = lazy(() => import("./pages/settings/Settings").then((m) => ({ default: m.Settings })));
const Cookies = lazy(() => import("./pages/Cookies").then((m) => ({ default: m.Cookies })));
const Account = lazy(() => import("./pages/Account").then((m) => ({ default: m.Account })));

const Users = lazy(() => import("./pages/admin/Users").then((m) => ({ default: m.Users })));
const Collections = lazy(() => import("./pages/admin/Collections").then((m) => ({ default: m.Collections })));
const Quality = lazy(() => import("./pages/admin/Quality").then((m) => ({ default: m.Quality })));
const Usage = lazy(() => import("./pages/admin/Usage").then((m) => ({ default: m.Usage })));
const Audit = lazy(() => import("./pages/admin/Audit").then((m) => ({ default: m.Audit })));

/** /admin/users and friends are the same pages as /users. */
function AdminRedirect() {
  const { page } = useParams();
  return <Navigate to={`/${page}`} replace />;
}

export function App() {
  return (
    <BrowserRouter>
      <PrivacyProvider>
      <AuthProvider>
        <Suspense fallback={<div className="centered muted" role="status">Loading…</div>}>
          <Routes>
            <Route path="/login" element={<Login />} />
            <Route path="/set-password" element={<SetPassword />} />
            <Route path="/setup" element={<SetupLink />} />
            <Route path="/cookies" element={<Cookies />} />
            <Route element={<Shell />}>
              <Route path="/ask" element={<Ask />} />
              <Route path="/ask/:conversationId" element={<Ask />} />
              <Route path="/documents" element={<Documents />} />
              <Route path="/documents/:id" element={<DocumentDetail />} />
              <Route path="/settings" element={<Settings />} />
              <Route path="/account" element={<Account />} />
              <Route path="/users" element={<Users />} />
              <Route path="/collections" element={<Collections />} />
              <Route path="/quality" element={<Quality />} />
              <Route path="/usage" element={<Usage />} />
              <Route path="/audit" element={<Audit />} />
              <Route path="/admin/:page" element={<AdminRedirect />} />
              <Route path="*" element={<Navigate to="/ask" replace />} />
            </Route>
          </Routes>
        </Suspense>
        <CookieBanner />
      </AuthProvider>
      </PrivacyProvider>
    </BrowserRouter>
  );
}
