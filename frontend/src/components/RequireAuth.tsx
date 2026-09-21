// Route guard. Bounces to /login when there's no usable session, remembering
// where the user was headed so sign-in can send them back there.

import { Box, CircularProgress } from "@mui/material";
import { Navigate, useLocation } from "react-router-dom";
import type { ReactNode } from "react";
import { useAuth } from "../auth/AuthContext";

export default function RequireAuth({ children }: { children: ReactNode }) {
  const { token, user, ready, authError, retryAuth, signOut } = useAuth();
  const location = useLocation();

  // A token in localStorage isn't proof of a live session -- wait for /api/auth/me
  // before rendering, or a stale token flashes the app then throws everyone out.
  if (token && !ready) {
    return (
      <Box sx={{ display: "grid", placeItems: "center", minHeight: "100vh" }}>
        <CircularProgress />
      </Box>
    );
  }

  if (!token) {
    return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;
  }

  if (!user && authError) {
    return (
      <Box sx={{ display: "grid", placeItems: "center", minHeight: "100vh", p: 3 }}>
        <Box sx={{ maxWidth: 420, border: "3px solid var(--ink)", p: 3, bgcolor: "var(--white)", color: "var(--ink)", boxShadow: "6px 6px 0px var(--ink)" }}>
          <Box sx={{ fontWeight: 700, fontSize: 16, mb: 1 }}>Unable to verify your session</Box>
          <Box sx={{ fontSize: 13, color: "#555555", mb: 2 }}>{authError}</Box>
          <Box sx={{ display: "flex", gap: 1.5 }}>
            <Box component="button" type="button" onClick={retryAuth} sx={{ border: "2px solid var(--ink)", bgcolor: "var(--yellow)", color: "var(--on-accent)", px: 2, py: 1, fontWeight: 700, cursor: "pointer" }}>
              Retry
            </Box>
            <Box component="button" type="button" onClick={signOut} sx={{ border: "2px solid var(--ink)", bgcolor: "var(--white)", color: "var(--ink)", px: 2, py: 1, fontWeight: 700, cursor: "pointer" }}>
              Sign out
            </Box>
          </Box>
        </Box>
      </Box>
    );
  }

  return <>{children}</>;
}
