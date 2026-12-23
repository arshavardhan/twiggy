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

function Protected({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  const loc = useLocation();
  if (loading) return <div className="grid h-full place-items-center text-sm text-ink-soft">Loading…</div>;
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
