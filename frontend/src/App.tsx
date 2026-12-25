import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import type { ReactNode } from "react";
import { useAuth } from "./auth/AuthContext";
import Approve from "./pages/Approve";
import { Login, Signup } from "./pages/Auth";
import Genie from "./pages/Genie";
import GroupPage from "./pages/GroupPage";
import Layout from "./pages/Layout";
import { OrderDetail, Orders } from "./pages/Orders";
import Profile from "./pages/Profile";
import { ToastProvider } from "./components/Toast";

/** Shown while the session is checked (the first request can take a few seconds on a cold server). */
function AppSkeleton() {
  const bar = "rounded-xl bg-line/70 animate-pulse motion-reduce:animate-none";
  return (
    <div className="flex h-full flex-col" role="status" aria-label="Loading Twiggy Genie" data-testid="app-skeleton">
      <div className="border-b border-line bg-paper/80">
        <div className="mx-auto flex max-w-7xl items-center gap-3 px-4 py-3">
          <div className="h-8 w-8 rounded-xl bg-saffron/80" /><div className={`h-5 w-32 ${bar}`} />
          <div className={`hidden h-6 w-48 rounded-full md:block ${bar}`} /><div className={`ml-auto h-9 w-64 ${bar}`} />
        </div>
      </div>
      <div className="mx-auto grid w-full max-w-7xl flex-1 gap-4 p-4 md:grid-cols-[14rem_1fr_20rem]">
        <div className={`hidden md:block ${bar}`} /><div className={`min-h-64 rounded-3xl ${bar}`} /><div className={`hidden md:block rounded-3xl ${bar}`} />
      </div>
      <span className="sr-only">Loading…</span>
    </div>
  );
}

function Protected({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  const loc = useLocation();
  if (loading) return <AppSkeleton />;
  if (!user) return <Navigate to="/login" replace state={{ from: loc.pathname }} />;
  return <>{children}</>;
}

export default function App() {
  return (
    <ToastProvider>
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/signup" element={<Signup />} />
      <Route path="/group/:code" element={<GroupPage />} />
      <Route element={<Protected><Layout /></Protected>}>
        <Route index element={<Genie />} />
        <Route path="orders" element={<Orders />} />
        <Route path="orders/:id" element={<OrderDetail />} />
        <Route path="profile" element={<Profile />} />
        <Route path="approve/:id" element={<Approve />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
    </ToastProvider>
  );
}
