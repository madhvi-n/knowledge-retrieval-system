import { lazy, Suspense } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";

import { AuthProvider } from "./auth";
import { Shell } from "./components/Shell";
import { Login } from "./pages/Login";
import { Placeholder } from "./pages/Placeholder";
import { SetPassword } from "./pages/SetPassword";
import { SetupLink } from "./pages/SetupLink";

// The Ask page brings the Markdown renderer with it, so it loads on demand.
const Ask = lazy(() => import("./pages/ask/Ask").then((m) => ({ default: m.Ask })));

const Documents = lazy(() => import("./pages/documents/Documents").then((m) => ({ default: m.Documents })));
const DocumentDetail = lazy(() => import("./pages/documents/DocumentDetail").then((m) => ({ default: m.DocumentDetail })));
const Settings = lazy(() => import("./pages/settings/Settings").then((m) => ({ default: m.Settings })));
const Account = lazy(() => import("./pages/Account").then((m) => ({ default: m.Account })));

const LATER = ["users:Users", "collections:Collections", "quality:Quality", "usage:Usage", "audit:Audit"];

export function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <Suspense fallback={<div className="centered muted" role="status">Loading…</div>}>
          <Routes>
            <Route path="/login" element={<Login />} />
            <Route path="/set-password" element={<SetPassword />} />
            <Route path="/setup" element={<SetupLink />} />
            <Route element={<Shell />}>
              <Route path="/ask" element={<Ask />} />
              <Route path="/ask/:conversationId" element={<Ask />} />
              <Route path="/documents" element={<Documents />} />
              <Route path="/documents/:id" element={<DocumentDetail />} />
              <Route path="/settings" element={<Settings />} />
              <Route path="/account" element={<Account />} />
              {LATER.map((s) => {
                const [path, title] = s.split(":");
                return <Route key={path} path={`/${path}`} element={<Placeholder title={title} />} />;
              })}
              <Route path="*" element={<Navigate to="/ask" replace />} />
            </Route>
          </Routes>
        </Suspense>
      </AuthProvider>
    </BrowserRouter>
  );
}
